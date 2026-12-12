"""Run manual issuer diagnostics from URLs and certificate files supplied by the user."""

import argparse
import json
import logging
import mimetypes
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from backend.services.authenticity.evidence_extractor import (
    CertificateEvidence,
    extract_evidence,
)
from backend.services.authenticity.field_matcher import compare_certificate_fields
from backend.services.authenticity.forensics import collect_forensic_signals
from backend.services.authenticity.issuers.base import (
    IssuerRecord,
    IssuerUnavailableError,
)
from backend.services.authenticity.issuers.registry import (
    find_adapter,
    unmatched_issuer_signal,
)
from backend.services.authenticity.safe_fetch import (
    FetchResult,
    SafeFetchError,
    safe_get,
)
from backend.services.authenticity.signature_checker import (
    SignatureCheckResult,
    check_pdf_signature,
)
from backend.services.authenticity.verdict_engine import decide
from backend.services.ocr_service import extract_text_from_file

logger = logging.getLogger("certiflow.live_diagnostics")

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_URLS_PATH = ROOT / "tests" / "live_urls.txt"
DEFAULT_CERTS_DIR = ROOT / "tests" / "live_certs"
SUPPORTED_CERTIFICATE_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
_BLOCKER_PATTERN = re.compile(
    r"\b(?:captcha|cloudflare|security challenge|verify you are human|"
    r"access denied|sign in to continue|login required|enable javascript)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LiveEntry:
    """One user-supplied issuer URL and expected certificate identity."""

    line_number: int
    url: str
    expected_holder: str
    expected_title: str
    certificate_filename: str | None = None


@dataclass
class FetchEvidence:
    """Structured observation for one issuer request attempt."""

    input_url: str
    final_url: str | None
    http_status: int | None
    page_title: str | None
    visible_text_length: int
    visible_text_preview: str
    adapter: str | None
    error_type: str | None = None
    blocked: bool = False


@dataclass
class LiveResult:
    """Verifier result and all fetch evidence for one input entry."""

    entry: LiveEntry
    source: str
    record_found: bool | None
    result: str
    reason: str
    adapter: str | None
    attempts: list[FetchEvidence] = field(default_factory=list)


def parse_live_urls(path: Path) -> list[LiveEntry]:
    """Parse `url | expected holder | expected title | optional filename` rows."""
    entries: list[LiveEntry] = []
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        columns = [column.strip() for column in line.split("|")]
        if len(columns) not in {3, 4} or not all(columns[:3]):
            raise ValueError(
                f"{path}:{line_number}: expected URL, holder name, title, "
                "and an optional certificate filename separated by '|'."
            )
        url, holder, title = columns[:3]
        try:
            parsed = urlsplit(url)
            valid_url = (
                parsed.scheme.lower() in {"http", "https"}
                and bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ValueError(f"{path}:{line_number}: URL must be a valid HTTP(S) URL.")

        filename = columns[3] if len(columns) == 4 else None
        if filename and (Path(filename).name != filename or filename in {".", ".."}):
            raise ValueError(
                f"{path}:{line_number}: certificate filename must be a file "
                "directly inside tests/live_certs/."
            )
        entries.append(
            LiveEntry(
                line_number=line_number,
                url=url,
                expected_holder=holder,
                expected_title=title,
                certificate_filename=filename or None,
            )
        )
    return entries


def _resolve_certificate_file(filename: str, certificates_dir: Path) -> Path:
    """Resolve a certificate file without allowing paths outside the live fixture folder."""
    root = certificates_dir.resolve()
    candidate = (root / filename).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("Certificate filename resolves outside tests/live_certs/.")
    if candidate.suffix.lower() not in SUPPORTED_CERTIFICATE_EXTENSIONS:
        raise ValueError(
            f"Unsupported certificate file type '{candidate.suffix or '(none)'}'."
        )
    if not candidate.is_file():
        raise FileNotFoundError(f"Certificate file not found: {candidate.name}")
    return candidate


def _read_certificate_evidence(
    entry: LiveEntry,
    certificates_dir: Path,
) -> tuple[CertificateEvidence, Path | None, str | None]:
    if not entry.certificate_filename:
        evidence = CertificateEvidence()
        evidence.urls.append(entry.url)
        return evidence, None, None

    path = _resolve_certificate_file(entry.certificate_filename, certificates_dir)
    extracted_text = extract_text_from_file(path).text
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    evidence = extract_evidence(path, media_type, extracted_text)
    if entry.url not in evidence.urls:
        evidence.urls.append(entry.url)
    return evidence, path, extracted_text


def _visible_page_observation(response: FetchResult) -> tuple[str | None, str]:
    """Extract a static HTML title and visible text from a plain HTTP response."""
    source = response.text or response.bytes.decode("utf-8", errors="replace")
    soup = BeautifulSoup(source, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    for element in soup(["head", "script", "style", "noscript", "template"]):
        element.decompose()
    body = soup.body or soup
    visible_text = re.sub(r"\s+", " ", body.get_text(" ", strip=True)).strip()
    return title, visible_text


def _looks_blocked(text: str, status: int | None, error: Exception | None = None) -> bool:
    if status in {401, 403, 429} or _BLOCKER_PATTERN.search(text):
        return True
    return bool(error and _BLOCKER_PATTERN.search(str(error)))


def _credential_id(adapter: object | None, url: str, evidence: CertificateEvidence) -> str | None:
    extractor = getattr(adapter, "credential_id_from_url", None)
    if callable(extractor):
        value = extractor(url)
        if isinstance(value, str) and value.strip():
            return value.strip()
    for candidate in evidence.credential_ids:
        if candidate.value.strip():
            return candidate.value.strip()
    return None


def diagnose_entry(entry: LiveEntry, certificates_dir: Path) -> LiveResult:
    """Extract optional local-file evidence, fetch the URL safely, and decide a verdict."""
    evidence, certificate_path, ocr_text = _read_certificate_evidence(entry, certificates_dir)
    adapter = find_adapter(entry.url, evidence, ocr_text or "")
    adapter_key = adapter.key if adapter is not None else None
    attempts: list[FetchEvidence] = []
    issuer_result: IssuerRecord | IssuerUnavailableError | None = None
    signals: list[dict[str, str]] = []

    if adapter is None:
        signals.append(unmatched_issuer_signal(entry.url))
    else:
        def fetch(url: str) -> FetchResult:
            try:
                response = safe_get(url)
            except SafeFetchError as exc:
                status = getattr(exc, "status", None)
                attempt = FetchEvidence(
                    input_url=url,
                    final_url=getattr(exc, "final_url", None),
                    http_status=status,
                    page_title=None,
                    visible_text_length=0,
                    visible_text_preview="",
                    adapter=adapter_key,
                    error_type=exc.__class__.__name__,
                    blocked=_looks_blocked(str(exc), status, exc),
                )
                attempts.append(attempt)
                logger.info("live_issuer_attempt %s", json.dumps(asdict(attempt)))
                raise

            title, visible_text = _visible_page_observation(response)
            attempt = FetchEvidence(
                input_url=url,
                final_url=response.final_url,
                http_status=response.status,
                page_title=title,
                visible_text_length=len(visible_text),
                visible_text_preview=visible_text[:500],
                adapter=adapter_key,
                blocked=_looks_blocked(visible_text, response.status),
            )
            attempts.append(attempt)
            logger.info("live_issuer_attempt %s", json.dumps(asdict(attempt)))
            return response

        try:
            issuer_result = adapter.lookup(entry.url, fetch)
        except IssuerUnavailableError as exc:
            issuer_result = exc
            signals.append(
                {
                    "code": "issuer_unavailable",
                    "severity": "info",
                    "message": f"The issuer response could not be read ({exc.reason}).",
                }
            )
        except SafeFetchError as exc:
            issuer_result = IssuerUnavailableError(
                "fetch_error",
                f"The issuer response could not be fetched ({exc.__class__.__name__}).",
            )
            signals.append(
                {
                    "code": "issuer_unavailable",
                    "severity": "info",
                    "message": f"The issuer response could not be fetched ({exc.__class__.__name__}).",
                }
            )
        if issuer_result is None and not attempts:
            signals.append(
                {
                    "code": "issuer_lookup_unavailable",
                    "severity": "info",
                    "message": "The selected adapter did not produce an issuer record.",
                }
            )

    record = issuer_result if isinstance(issuer_result, IssuerRecord) else None
    credential_id = _credential_id(adapter, entry.url, evidence)
    comparison = compare_certificate_fields(
        {
            "person_name": entry.expected_holder,
            "certificate_title": entry.expected_title,
            "organizer": None,
            "start_date": None,
            "end_date": None,
            "credential_id": credential_id,
        },
        record if record and record.found else None,
        account_name=entry.expected_holder,
    )
    signals.extend(
        collect_forensic_signals(
            evidence,
            person_name=entry.expected_holder,
            credential_id=credential_id,
            user_id=0,
            other_certificates=[],
        )
    )
    signature = (
        check_pdf_signature(str(certificate_path))
        if certificate_path and certificate_path.suffix.lower() == ".pdf"
        else SignatureCheckResult(present=False, intact=False, trusted=False)
    )
    verdict, _confidence, _method, reason = decide(
        evidence,
        issuer_result,
        comparison,
        signature,
        signals,
    )
    return LiveResult(
        entry=entry,
        source=(
            f"live_urls.txt:{entry.line_number}"
            + (f" ({entry.certificate_filename})" if entry.certificate_filename else "")
        ),
        record_found=record.found if record is not None else None,
        result=verdict,
        reason=reason,
        adapter=adapter_key,
        attempts=attempts,
    )


def _clean_cell(value: Any) -> str:
    return str(value if value is not None else "—").replace("|", "\\|").replace("\n", " ")


def print_results(results: list[LiveResult]) -> None:
    """Print one table row per input entry or fetch attempt."""
    headers = (
        "source",
        "URL",
        "HTTP status",
        "page title",
        "visible text length",
        "blocked?",
        "record found",
        "result",
        "reason",
    )
    print("| " + " | ".join(headers) + " |")
    print("| " + " | ".join("---" for _ in headers) + " |")
    for result in results:
        attempts: list[FetchEvidence | None] = result.attempts or [None]
        for attempt in attempts:
            url = result.entry.url
            if attempt is not None:
                url = attempt.input_url
                if attempt.final_url and attempt.final_url != attempt.input_url:
                    url = f"{attempt.input_url} -> {attempt.final_url}"
            values = (
                result.source,
                url,
                attempt.http_status if attempt else None,
                attempt.page_title if attempt else None,
                attempt.visible_text_length if attempt else None,
                attempt.blocked if attempt else None,
                result.record_found,
                result.result,
                result.reason,
            )
            print("| " + " | ".join(_clean_cell(value) for value in values) + " |")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--urls", type=Path, default=DEFAULT_URLS_PATH)
    parser.add_argument("--certs", type=Path, default=DEFAULT_CERTS_DIR)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        entries = parse_live_urls(args.urls)
        results = [diagnose_entry(entry, args.certs) for entry in entries]
    except (OSError, ValueError) as exc:
        print(f"Diagnostic input error: {exc}", file=sys.stderr)
        return 2

    if not results:
        print(f"No live URLs found in {args.urls}. Add entries before running diagnostics.")
        return 0
    print_results(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
