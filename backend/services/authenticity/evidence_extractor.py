"""Extract credential identifiers, verification URLs, QR payloads, and PDF signals."""

import io
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

_CREDENTIAL_LABEL = re.compile(
    r"(?P<label>"
    r"certificate\s*(?:id|no\.?|number)"
    r"|credential\s*(?:id|no\.?|number)"
    r"|cert\s*(?:id|no\.?|#|number)"
    r"|verification\s*(?:code|id|number)"
    r"|license\s*(?:no\.?|number|id)?"
    r"|serial\s*(?:no\.?|number|id)"
    r")\s*[:#\-]?\s*",
    flags=re.IGNORECASE,
)
_ID_VALUE = re.compile(r"[A-Z0-9][A-Z0-9._/-]{2,99}", flags=re.IGNORECASE)
_UDEMY_ID = re.compile(r"\bUC-[A-Z0-9]{4,}\b", flags=re.IGNORECASE)
_COURSERA_ID = re.compile(
    r"\b(?:[A-Z0-9]{8,}(?:-[A-Z0-9]{4,})+|[A-Z0-9]{12,})\b",
    flags=re.IGNORECASE,
)
_URL_START = re.compile(r"https?\s*:\s*/\s*/|www\s*\.", flags=re.IGNORECASE)
_URL_ENDING_PUNCTUATION = ".,;:!?)]}>\"'"
_TRACKING_QUERY_KEYS = {
    "_ga",
    "_gl",
    "dclid",
    "fbclid",
    "gclid",
    "gclsrc",
    "igshid",
    "mc_cid",
    "mc_eid",
    "mkt_tok",
    "msclkid",
    "ref_src",
    "trackingid",
    "trk",
    "ttclid",
    "vero_id",
    "vero_conv",
    "twclid",
    "yclid",
}
_Item = TypeVar("_Item")


@dataclass(frozen=True)
class CredentialIdCandidate:
    """Credential identifier observed in a source document."""

    label: str
    value: str
    source: str


@dataclass(frozen=True)
class URLCandidate:
    """Verification URL observed in a specific certificate evidence source."""

    url: str
    source: str


@dataclass
class CertificateEvidence:
    """Normalized evidence extracted from a certificate upload."""

    credential_ids: list[CredentialIdCandidate] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    url_candidates: list[URLCandidate] = field(default_factory=list)
    qr_payloads: list[str] = field(default_factory=list)
    pdf_metadata: dict[str, object] | None = None
    has_signature_fields: bool = False
    media_type: str | None = None
    ocr_text: str = ""
    pdf_text: str = ""


def _normalize_url(raw_url: str) -> str | None:
    """Normalize a verification URL and remove common tracking parameters."""
    candidate = re.sub(r"\s+", "", raw_url).rstrip(_URL_ENDING_PUNCTUATION)
    if candidate[:4].lower() == "www.":
        candidate = "https://" + candidate

    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        if parsed.scheme.lower() not in {"http", "https"} or not hostname:
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        normalized_host = hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if not normalized_host:
            return None
        port = parsed.port
    except (UnicodeError, ValueError):
        return None

    host = f"[{normalized_host}]" if ":" in normalized_host else normalized_host
    netloc = f"{host}:{port}" if port is not None else host
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not key.casefold().startswith("utm_")
            and key.casefold() not in _TRACKING_QUERY_KEYS
        ],
        doseq=True,
    )
    path = parsed.path.rstrip("/")
    return urlunsplit(("https", netloc, path, query, ""))


def normalize_verification_url(value: str) -> str | None:
    """Normalize a user-provided verification URL using the evidence URL rules."""
    return _normalize_url(value)


def _extract_urls(text: str) -> list[str]:
    """Find URLs despite whitespace inserted around punctuation by OCR."""
    urls: list[str] = []
    for match in _URL_START.finditer(text):
        # OCR often inserts spaces around URL punctuation or wraps a URL at a line break.
        probe_end = min(len(text), match.start() + 2048)
        probe = text[match.start() : probe_end]
        probe = re.sub(r"\s*([:/?&#=%._+\-])\s*", r"\1", probe)
        probe = re.sub(r"(?<=//)\s+", "", probe, count=1)
        probe = re.sub(r"(?<=[./?&#=%_\-])[\r\n]+\s*|\s*[\r\n]+(?=[./?&#=%_\-])", "", probe)
        token = re.match(r"[^\s<>\"']+", probe)
        if token:
            normalized = _normalize_url(token.group(0))
            if normalized:
                urls.append(normalized)
    return _deduplicate(urls, key=lambda value: value)


def _deduplicate(items: list[_Item], key: Callable[[_Item], object]) -> list[_Item]:
    """Preserve first-seen order while removing equivalent values."""
    result: list[_Item] = []
    seen: set[object] = set()
    for item in items:
        marker = key(item)
        if marker not in seen:
            seen.add(marker)
            result.append(item)
    return result


def _extract_credential_ids(text: str, source: str) -> list[CredentialIdCandidate]:
    """Find labeled IDs and common Udemy/Coursera credential patterns."""
    candidates: list[CredentialIdCandidate] = []
    for label_match in _CREDENTIAL_LABEL.finditer(text):
        remaining = text[label_match.end() : label_match.end() + 180]
        value_match = _ID_VALUE.search(remaining)
        if value_match:
            candidates.append(
                CredentialIdCandidate(
                    label=re.sub(r"\s+", " ", label_match.group("label")).strip(),
                    value=value_match.group(0).strip("._/-"),
                    source=source,
                )
            )

    for pattern, label in ((_UDEMY_ID, "Udemy credential ID"), (_COURSERA_ID, "Credential ID")):
        for match in pattern.finditer(text):
            if label == "Credential ID" and not any(char.isdigit() for char in match.group(0)):
                continue
            candidates.append(
                CredentialIdCandidate(
                    label=label,
                    value=match.group(0),
                    source=source,
                )
            )

    return _deduplicate(
        candidates,
        key=lambda item: (item.value.casefold(), item.source.casefold()),
    )


def _extract_qr_credential_ids(payload: str) -> list[CredentialIdCandidate]:
    """Extract credential identifiers encoded directly in a QR payload."""
    candidates = _extract_credential_ids(payload, "qr_code")
    try:
        decoded = json.loads(payload)
    except (json.JSONDecodeError, TypeError):
        decoded = None
    if isinstance(decoded, dict):
        for key in ("credential_id", "credentialId", "credentialID", "id"):
            value = decoded.get(key)
            if isinstance(value, str) and value.strip():
                candidates.append(
                    CredentialIdCandidate("QR credential ID", value.strip(), "qr_code")
                )
    elif re.fullmatch(r"[A-Z0-9][A-Z0-9._/-]{2,99}", payload, re.IGNORECASE):
        candidates.append(CredentialIdCandidate("QR credential ID", payload, "qr_code"))
    return _deduplicate(
        candidates,
        key=lambda item: (item.value.casefold(), item.source.casefold()),
    )


def _decode_qr_codes(image: Image.Image) -> list[str]:
    """Decode QR payloads; decoder errors and unavailable optional imports yield no payloads."""
    try:
        import zxingcpp

        decoded = zxingcpp.read_barcodes(image)
        qr_format = zxingcpp.BarcodeFormat.QRCode
        return [
            result.text.strip()
            for result in decoded
            if result.format == qr_format and isinstance(result.text, str) and result.text.strip()
        ]
    except Exception as exc:
        logger.debug("QR decoding was unavailable for an evidence image: %s", exc.__class__.__name__)
        return []


def _extract_pdf_evidence(
    path: Path,
) -> tuple[list[str], list[str], dict[str, object], bool, str]:
    """Read PDF links, metadata, fonts, signatures, text, and rendered QR payloads."""
    import fitz

    urls: list[str] = []
    qr_payloads: list[str] = []
    fonts: set[str] = set()
    page_text: list[str] = []

    with fitz.open(path) as document:
        metadata = document.metadata or {}
        for page in document:
            page_text.append(page.get_text("text") or "")
            try:
                for link in page.get_links():
                    uri = link.get("uri")
                    if isinstance(uri, str):
                        normalized = _normalize_url(uri)
                        if normalized:
                            urls.append(normalized)
            except (RuntimeError, ValueError):
                logger.debug("Unable to read a PDF page link annotation.")

            try:
                for font in page.get_fonts(full=True):
                    if len(font) > 3 and font[3]:
                        fonts.add(str(font[3]))
            except (RuntimeError, ValueError):
                logger.debug("Unable to read embedded fonts from a PDF page.")

            try:
                pixmap = page.get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72), alpha=False)
                with Image.open(io.BytesIO(pixmap.tobytes("png"))) as rendered:
                    qr_payloads.extend(_decode_qr_codes(rendered))
            except Exception as exc:
                logger.debug("Unable to decode QR codes from a PDF page: %s", exc.__class__.__name__)

        has_signature_fields = False
        for page in document:
            try:
                widgets = page.widgets()
                if widgets and any(
                    getattr(widget, "field_type", None) == fitz.PDF_WIDGET_TYPE_SIGNATURE
                    for widget in widgets
                ):
                    has_signature_fields = True
                    break
            except (RuntimeError, ValueError):
                logger.debug("Unable to inspect PDF signature fields.")

        raw_pdf = path.read_bytes()
        xref_sections = len(re.findall(rb"\bstartxref\s+\d+\s+%%EOF\b", raw_pdf))
        pdf_metadata: dict[str, object] = {
            "producer": metadata.get("producer"),
            "creator": metadata.get("creator"),
            "creationDate": metadata.get("creationDate"),
            "modDate": metadata.get("modDate"),
            "encryption": bool(document.is_encrypted),
            "page_count": document.page_count,
            "xref_sections": xref_sections,
            "incremental_updates": max(0, xref_sections - 1),
            "embedded_fonts": sorted(fonts, key=str.casefold),
        }

    return urls, qr_payloads, pdf_metadata, has_signature_fields, "\n".join(page_text)


def extract_evidence(
    file_path: str | Path,
    media_type: str,
    ocr_text: str,
) -> CertificateEvidence:
    """Collect and normalize credential evidence from an uploaded image or PDF."""
    path = Path(file_path)
    text_sources = [("ocr_text", ocr_text or "")]
    evidence = CertificateEvidence(
        media_type=media_type.split(";", maxsplit=1)[0].strip().lower(),
        ocr_text=ocr_text or "",
    )
    urls: list[str] = []
    url_candidates: list[URLCandidate] = []

    if media_type.split(";", maxsplit=1)[0].strip().lower() == "application/pdf":
        pdf_urls, pdf_qr_payloads, pdf_metadata, has_signatures, pdf_text = _extract_pdf_evidence(path)
        urls.extend(pdf_urls)
        url_candidates.extend(
            URLCandidate(url=url, source="pdf_annotation") for url in pdf_urls
        )
        evidence.qr_payloads.extend(pdf_qr_payloads)
        evidence.pdf_metadata = pdf_metadata
        evidence.has_signature_fields = has_signatures
        evidence.pdf_text = pdf_text
        text_sources.append(("pdf_text", pdf_text))
    elif media_type.split(";", maxsplit=1)[0].strip().lower().startswith("image/"):
        try:
            with Image.open(path) as image:
                evidence.qr_payloads.extend(_decode_qr_codes(image))
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            logger.debug("Unable to read image QR evidence: %s", exc.__class__.__name__)

    for source, text in text_sources:
        evidence.credential_ids.extend(_extract_credential_ids(text, source))
        extracted_urls = _extract_urls(text)
        urls.extend(extracted_urls)
        url_candidates.extend(
            URLCandidate(url=url, source=source) for url in extracted_urls
        )

    for payload in evidence.qr_payloads:
        evidence.credential_ids.extend(_extract_qr_credential_ids(payload))
        normalized = _normalize_url(payload)
        if normalized:
            urls.append(normalized)
            url_candidates.append(URLCandidate(url=normalized, source="qr_code"))

    evidence.credential_ids = _deduplicate(
        evidence.credential_ids,
        key=lambda item: (item.value.casefold(), item.source.casefold()),
    )
    evidence.urls = _deduplicate(
        urls,
        key=lambda value: value,
    )
    evidence.url_candidates = _deduplicate(
        url_candidates,
        key=lambda item: (item.url, item.source),
    )
    evidence.qr_payloads = _deduplicate(
        [payload.strip() for payload in evidence.qr_payloads if payload.strip()],
        key=lambda value: value,
    )
    return evidence
