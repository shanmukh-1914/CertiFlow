"""Orchestrate issuer-backed authenticity checks and persist their evidence."""

import json
import logging
import math
import os
import re
import time
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Certificate, CertificateAuthenticityCheck, User, utc_now
from backend.services.authenticity.browser_fetch import (
    BrowserFetchResult,
    fetch_browser_page,
)
from backend.services.authenticity.evidence_extractor import (
    CertificateEvidence,
    extract_evidence,
    normalize_verification_url,
)
from backend.services.authenticity.field_matcher import (
    compare_certificate_fields,
    compare_title,
)
from backend.services.authenticity.forensics import collect_forensic_signals
from backend.services.authenticity.issuers.base import (
    IssuerRecord,
    IssuerUnavailableError,
)
from backend.services.authenticity.issuers.adapters import CredlyAdapter
from backend.services.authenticity.issuers.registry import (
    find_adapter,
    unmatched_issuer_signal,
)
from backend.services.authenticity.safe_fetch import (
    FetchTimeoutError,
    FetchResult,
    SafeFetchError,
    safe_get,
)
from backend.services.authenticity.signature_checker import (
    SignatureCheckResult,
    check_pdf_signature,
)
from backend.services.authenticity.verdict_engine import decide
from backend.services.testing_fakes import testing_fake_enabled

logger = logging.getLogger(__name__)
TOTAL_TIMEOUT_SECONDS = 45.0
MAX_FETCH_TIMEOUT_SECONDS = 10.0
AWS_CLOUD_PRACTITIONER_TITLE = "AWS Certified Cloud Practitioner"
AWS_ISSUER_PHRASE = "Amazon Web Services"
_URL_PATTERN = re.compile(r"https?://[^\s<>'\"]+", re.IGNORECASE)
_SENSITIVE_VALUE_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password)\b(\s*[:=]\s*)[^\s&]+"
)


def authenticity_enabled() -> bool:
    """Return whether automatic and user-triggered authenticity checks are enabled."""
    value = os.getenv("AUTHENTICITY_ENABLED", "true").strip().casefold()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError("AUTHENTICITY_ENABLED must be a boolean value.")


def _fetch_configuration() -> tuple[float, int]:
    try:
        configured_timeout = float(
            os.getenv("AUTHENTICITY_FETCH_TIMEOUT_SECONDS", "10")
        )
    except ValueError as exc:
        raise RuntimeError(
            "AUTHENTICITY_FETCH_TIMEOUT_SECONDS must be a valid number."
        ) from exc
    if not math.isfinite(configured_timeout) or configured_timeout <= 0:
        raise RuntimeError(
            "AUTHENTICITY_FETCH_TIMEOUT_SECONDS must be greater than zero."
        )

    try:
        max_bytes = int(os.getenv("AUTHENTICITY_MAX_FETCH_BYTES", "2000000"))
    except ValueError as exc:
        raise RuntimeError(
            "AUTHENTICITY_MAX_FETCH_BYTES must be a valid integer."
        ) from exc
    if max_bytes <= 0:
        raise RuntimeError("AUTHENTICITY_MAX_FETCH_BYTES must be greater than zero.")

    return min(configured_timeout, MAX_FETCH_TIMEOUT_SECONDS), max_bytes


def _media_type(file_path: str) -> str:
    suffix = Path(file_path).suffix.casefold()
    return {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
    }.get(suffix, "application/octet-stream")


def _extract_ocr_text(file_path: str) -> str:
    from backend.services.ocr_service import extract_text_from_file

    return extract_text_from_file(file_path).text


def _stored_ocr_text(certificate: Certificate) -> str | None:
    details = certificate.additional_details
    if not isinstance(details, dict):
        return None
    for key in ("ocr_text", "extracted_text"):
        value = details.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _json_safe(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _issuer_record_json(record: IssuerRecord | None) -> dict[str, Any] | None:
    return _json_safe(record) if record is not None else None


def _safe_error_message(error: Exception) -> str:
    message = str(error).replace("\r", " ").replace("\n", " ").strip()
    message = _URL_PATTERN.sub("[issuer URL redacted]", message)
    message = _SENSITIVE_VALUE_PATTERN.sub(r"\1\2[redacted]", message)
    message = re.sub(r"\s+", " ", message)
    if not message:
        message = error.__class__.__name__
    return message[:1000]


def _credential_candidate_from_evidence(
    evidence: CertificateEvidence,
) -> tuple[str | None, str | None]:
    priorities = {"qr_code": 0, "ocr_text": 1, "pdf_text": 2}
    candidates = sorted(
        evidence.credential_ids,
        key=lambda candidate: priorities.get(candidate.source, 3),
    )
    for candidate in candidates:
        if candidate.value.strip():
            return candidate.value.strip(), candidate.source
    return None, None


def _url_candidate_from_evidence(
    evidence: CertificateEvidence,
) -> tuple[str | None, str | None]:
    priorities = {
        "qr_code": 0,
        "pdf_annotation": 1,
        "ocr_text": 2,
        "pdf_text": 3,
    }
    candidates = sorted(
        evidence.url_candidates,
        key=lambda candidate: priorities.get(candidate.source, 4),
    )
    for candidate in candidates:
        normalized = normalize_verification_url(candidate.url)
        if normalized:
            return normalized, candidate.source
    for url in evidence.urls:
        normalized = normalize_verification_url(url)
        if normalized:
            return normalized, "extracted"
    return None, None


def _normalize_url(value: Any) -> str | None:
    if value is None:
        return None
    return normalize_verification_url(str(value))


def _credential_id_from_url(adapter: object | None, url: str | None) -> str | None:
    if adapter is None or not url:
        return None
    extractor = getattr(adapter, "credential_id_from_url", None)
    if not callable(extractor):
        return None
    value = extractor(url)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _field_comparison_json(comparison: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return _json_safe(comparison)


def _static_page_summary(text: str | None) -> tuple[str | None, str, int]:
    if not text:
        return None, "", 0
    soup = BeautifulSoup(text, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else None
    for element in soup(["head", "script", "style", "noscript", "template"]):
        element.decompose()
    body = soup.body or soup
    visible_text = re.sub(r"\s+", " ", body.get_text(" ", strip=True)).strip()
    return title, visible_text[:500], len(visible_text)


def _append_browser_evidence(
    fetch_details: list[dict[str, Any]],
    result: BrowserFetchResult | IssuerUnavailableError,
    *,
    requested_url: str,
    adapter: str,
) -> None:
    if isinstance(result, IssuerUnavailableError):
        evidence = getattr(result, "evidence", {})
        fetch_entry = {
            "requested_url": requested_url,
            "final_url": evidence.get("final_url"),
            "http_status": evidence.get("http_status"),
            "page_title": evidence.get("page_title"),
            "visible_text_preview": evidence.get("visible_text", ""),
            "visible_text_length": evidence.get("visible_text_length", 0),
            "adapter": adapter,
            "fetcher": "playwright",
            "error_type": result.reason,
        }
        fetch_details.append(fetch_entry)
        logger.info(
            "Authenticity issuer attempt %s",
            json.dumps(fetch_entry, ensure_ascii=False),
        )
        return
    fetch_entry = {
        "requested_url": requested_url,
        "final_url": result.final_url,
        "http_status": result.status,
        "page_title": result.page_title,
        "visible_text_preview": result.visible_text[:500],
        "visible_text_length": len(result.visible_text),
        "adapter": adapter,
        "fetcher": "playwright",
        "json_response_count": len(result.json_responses),
        "screenshot_path": result.screenshot_path,
    }
    fetch_details.append(fetch_entry)
    logger.info(
        "Authenticity issuer attempt %s",
        json.dumps(fetch_entry, ensure_ascii=False),
    )


def _apply_aws_credly_comparisons(
    comparison: dict[str, dict[str, Any]],
    record: IssuerRecord,
) -> bool:
    """Apply AWS-specific issuer and title requirements to Credly record comparisons."""
    issuer_matches = AWS_ISSUER_PHRASE.casefold() in (
        record.issuer_org or ""
    ).casefold()
    comparison["issuer_org"] = {
        "certificate_value": AWS_ISSUER_PHRASE,
        "issuer_value": record.issuer_org,
        "match_level": "match" if issuer_matches else "mismatch",
        "score": 1.0 if issuer_matches else 0.0,
    }

    required_title = compare_title(AWS_CLOUD_PRACTITIONER_TITLE, record.title)
    if required_title["match_level"] != "match":
        title_comparison = dict(comparison["certificate_title"])
        title_comparison["match_level"] = "mismatch"
        title_comparison["score"] = min(
            float(title_comparison.get("score") or 0.0),
            float(required_title.get("score") or 0.0),
        )
        comparison["certificate_title"] = title_comparison
    return issuer_matches


def _new_or_queued_check(
    db: Session,
    certificate_id: int,
    check_id: int | None,
) -> CertificateAuthenticityCheck:
    if check_id is not None:
        check = db.get(CertificateAuthenticityCheck, check_id)
        if check is None or check.certificate_id != certificate_id:
            raise LookupError("Queued authenticity check not found.")
        if check.status not in {"queued", "running"}:
            raise ValueError("Authenticity check is no longer queued.")
        check.status = "running"
        check.error = None
        check.checked_at = utc_now()
    else:
        check = CertificateAuthenticityCheck(
            certificate_id=certificate_id,
            verdict="unverifiable",
            confidence=0.0,
            method="none",
            summary="Authenticity verification is in progress.",
            status="running",
            checked_at=utc_now(),
        )
        db.add(check)
    certificate = db.get(Certificate, certificate_id)
    if certificate is not None:
        certificate.authenticity_verdict = (
            check.status if check.status in {"queued", "running"} else check.verdict
        )
    db.commit()
    db.refresh(check)
    return check


def _sync_certificate_authenticity_verdict(
    db: Session,
    certificate: Certificate,
) -> None:
    latest_check = db.scalar(
        select(CertificateAuthenticityCheck)
        .where(CertificateAuthenticityCheck.certificate_id == certificate.id)
        .order_by(
            CertificateAuthenticityCheck.checked_at.desc(),
            CertificateAuthenticityCheck.id.desc(),
        )
        .limit(1)
    )
    if latest_check is not None:
        certificate.authenticity_verdict = (
            latest_check.status
            if latest_check.status in {"queued", "running"}
            else latest_check.verdict
        )


def _persist_failure(
    db: Session,
    certificate_id: int,
    check_id: int,
    error: Exception,
    debug_details: dict[str, Any],
) -> CertificateAuthenticityCheck:
    db.rollback()
    check = db.get(CertificateAuthenticityCheck, check_id)
    if check is None:
        raise LookupError("Authenticity check could not be reloaded after failure.")
    check.verdict = "error"
    check.confidence = 0.0
    check.status = "failed"
    check.error = _safe_error_message(error)
    check.summary = "Authenticity verification could not be completed because an unexpected error occurred."
    check.debug_details = _json_safe(debug_details)
    check.checked_at = utc_now()
    certificate = db.get(Certificate, certificate_id)
    if certificate is not None:
        _sync_certificate_authenticity_verdict(db, certificate)
    db.commit()
    db.refresh(check)
    return check


def run_authenticity_check(
    db: Session,
    certificate_id: int,
    credential_id_override: str | None = None,
    url_override: str | None = None,
    *,
    _check_id: int | None = None,
    _ocr_text: str | None = None,
) -> CertificateAuthenticityCheck:
    """Run one issuer verification and persist its result and supporting evidence."""
    certificate = db.get(Certificate, certificate_id)
    if certificate is None:
        raise LookupError("Certificate not found for authenticity verification.")

    check = _new_or_queued_check(db, certificate_id, _check_id)
    deadline = time.monotonic() + TOTAL_TIMEOUT_SECONDS
    debug_details: dict[str, Any] = {
        "credential_id_source": None,
        "verification_url_source": None,
        "adapter": None,
        "fetches": [],
        "issuer_fields": {},
        "comparisons": {},
    }
    try:
        configured_timeout, max_fetch_bytes = _fetch_configuration()
        user = db.get(User, certificate.user_id)
        if user is None:
            raise LookupError("Certificate owner not found.")

        ocr_text = (
            _ocr_text
            if _ocr_text is not None
            else _stored_ocr_text(certificate) or _extract_ocr_text(certificate.file_path)
        )
        if time.monotonic() >= deadline:
            raise TimeoutError("Authenticity verification exceeded its 45-second time budget.")

        media_type = _media_type(certificate.file_path)
        evidence = extract_evidence(certificate.file_path, media_type, ocr_text)
        manual_credential_id = (credential_id_override or "").strip() or None
        manual_url = _normalize_url(url_override)
        extracted_url, extracted_url_source = _url_candidate_from_evidence(evidence)
        stored_url = _normalize_url(certificate.verification_url)
        verification_url = manual_url or extracted_url or stored_url
        verification_url_source = (
            "user_override"
            if manual_url
            else extracted_url_source
            if extracted_url
            else "stored_certificate"
            if stored_url
            else None
        )
        if verification_url and verification_url not in evidence.urls:
            evidence.urls.append(verification_url)

        adapter = find_adapter(verification_url, evidence, ocr_text)
        debug_details["verification_url_source"] = verification_url_source
        debug_details["adapter"] = adapter.key if adapter is not None else None
        signals: list[dict[str, str]] = []
        issuer_result: IssuerRecord | IssuerUnavailableError | None = None
        issuer_key = adapter.key if adapter is not None else None
        lookup_attempted = False
        lookup_unavailable = False
        fetch_details = debug_details["fetches"]

        url_credential_id = _credential_id_from_url(adapter, verification_url)
        extracted_credential_id, extracted_credential_source = (
            _credential_candidate_from_evidence(evidence)
        )
        credential_id = (
            manual_credential_id
            or url_credential_id
            or extracted_credential_id
            or certificate.credential_id
        )
        credential_id_source = (
            "user_override"
            if manual_credential_id
            else f"{verification_url_source}_url"
            if url_credential_id and verification_url_source
            else extracted_credential_source
            if extracted_credential_id
            else "stored_certificate"
            if certificate.credential_id
            else None
        )
        debug_details["credential_id_source"] = credential_id_source

        if adapter is None:
            if verification_url or credential_id:
                signals.append(unmatched_issuer_signal(verification_url))
        else:
            if verification_url is None and credential_id is not None:
                verification_url = adapter.build_verification_url(credential_id)
                if verification_url:
                    verification_url = _normalize_url(verification_url)
                    verification_url_source = "adapter_derived_from_credential_id"
            debug_details["verification_url_source"] = verification_url_source

            if verification_url or credential_id:
                if testing_fake_enabled("TESTING_FAKE_AI"):
                    not_found = "NOT-FOUND" in (credential_id or "").upper()
                    fake_issuer_org = (
                        "Amazon Web Services Training and Certification"
                        if re.search(
                            r"\b(?:aws|amazon web services)\b",
                            " ".join(
                                value
                                for value in (
                                    certificate.organizer or "",
                                    certificate.certificate_title or "",
                                    ocr_text or "",
                                )
                                if value
                            ),
                            flags=re.IGNORECASE,
                        )
                        else certificate.organizer or "Credly"
                    )
                    issuer_result = IssuerRecord(
                        found=not not_found,
                        holder_name=None if not_found else user.full_name,
                        title=None if not_found else certificate.certificate_title,
                        issuer_org=fake_issuer_org,
                        issue_date=None if not_found else (
                            certificate.start_date.isoformat()
                            if certificate.start_date
                            else None
                        ),
                        credential_id=credential_id,
                        extra={"method": "issuer_page"},
                        source_url=verification_url,
                        raw_excerpt=(
                            "No credential record found in the deterministic E2E issuer response."
                            if not_found
                            else "Credential record matched in the deterministic E2E issuer response."
                        ),
                    )
                    lookup_attempted = True
                else:
                    def fetch_issuer(url: str):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0.1:
                            raise FetchTimeoutError(
                                "Authenticity verification exceeded its 45-second time budget."
                            )
                        timeout = min(
                            configured_timeout,
                            MAX_FETCH_TIMEOUT_SECONDS,
                            remaining / 2,
                        )
                        try:
                            result = safe_get(
                                url,
                                max_bytes=max_fetch_bytes,
                                timeout=timeout,
                            )
                        except SafeFetchError as exc:
                            fetch_entry = {
                                "requested_url": url,
                                "final_url": getattr(exc, "final_url", None),
                                "http_status": getattr(exc, "status", None),
                                "page_title": None,
                                "visible_text_preview": "",
                                "visible_text_length": 0,
                                "adapter": adapter.key,
                                "fetcher": "httpx",
                                "error_type": exc.__class__.__name__,
                            }
                            fetch_details.append(fetch_entry)
                            logger.info(
                                "Authenticity issuer attempt %s",
                                json.dumps(fetch_entry, ensure_ascii=False),
                            )
                            raise
                        page_title, visible_text_preview, visible_text_length = (
                            _static_page_summary(result.text)
                        )
                        fetch_entry = {
                            "requested_url": url,
                            "final_url": result.final_url,
                            "http_status": result.status,
                            "page_title": page_title,
                            "visible_text_preview": visible_text_preview,
                            "visible_text_length": visible_text_length,
                            "adapter": adapter.key,
                            "fetcher": "httpx",
                            "error_type": None,
                        }
                        fetch_details.append(fetch_entry)
                        logger.info(
                            "Authenticity issuer attempt %s",
                            json.dumps(fetch_entry, ensure_ascii=False),
                        )
                        return result

                    browser_fallback_attempted = False

                    def fetch_with_browser_fallback(
                        lookup_target: str,
                        initial_error: IssuerUnavailableError,
                    ) -> IssuerRecord | IssuerUnavailableError | None:
                        nonlocal browser_fallback_attempted
                        browser_reasons = {
                            "js_rendered",
                            "unrecognized_response",
                            "network_error",
                            "http_error",
                            "empty_response",
                        }
                        if initial_error.reason not in browser_reasons:
                            return initial_error
                        browser_fallback_attempted = True
                        browser_url = verification_url or lookup_target
                        try:
                            browser_result = fetch_browser_page(
                                browser_url,
                                holder_name=certificate.person_name or user.full_name,
                                credential_id=credential_id,
                                check_id=check.id,
                                upload_dir=os.getenv(
                                    "UPLOAD_DIR",
                                    "./backend/uploads",
                                ),
                            )
                        except IssuerUnavailableError as browser_error:
                            _append_browser_evidence(
                                fetch_details,
                                browser_error,
                                requested_url=browser_url,
                                adapter=adapter.key,
                            )
                            return browser_error

                        _append_browser_evidence(
                            fetch_details,
                            browser_result,
                            requested_url=browser_url,
                            adapter=adapter.key,
                        )
                        browser_response = FetchResult(
                            final_url=browser_result.final_url,
                            status=browser_result.status,
                            content_type="text/html",
                            text=browser_result.html,
                            bytes=browser_result.html.encode("utf-8"),
                            json_responses=browser_result.json_responses,
                        )
                        return adapter.lookup(
                            lookup_target,
                            lambda _url: browser_response,
                        )

                    try:
                        lookup_target = verification_url or credential_id
                        lookup_attempted = True
                        issuer_result = adapter.lookup(lookup_target, fetch_issuer)
                    except IssuerUnavailableError as exc:
                        issuer_result = fetch_with_browser_fallback(lookup_target, exc)
                        lookup_unavailable = not isinstance(
                            issuer_result,
                            IssuerRecord,
                        )
                        reason = re.sub(r"[^a-zA-Z0-9 _-]", "", exc.reason)[:80]
                        if lookup_unavailable:
                            unavailable_reason = (
                                issuer_result.reason
                                if isinstance(issuer_result, IssuerUnavailableError)
                                else reason or "unavailable"
                            )
                            signals.append(
                                {
                                    "code": "issuer_unavailable",
                                    "severity": "info",
                                    "message": (
                                        "The official issuer record could not be read "
                                        f"({unavailable_reason})."
                                    ),
                                }
                            )

                    if (
                        isinstance(issuer_result, IssuerRecord)
                        and issuer_result.found
                        and getattr(adapter, "key", None) == "credly"
                        and not browser_fallback_attempted
                        and (not issuer_result.issue_date or not issuer_result.expiry_date)
                    ):
                        browser_url = verification_url or issuer_result.source_url or ""
                        try:
                            browser_result = fetch_browser_page(
                                browser_url,
                                holder_name=certificate.person_name or user.full_name,
                                credential_id=credential_id,
                                check_id=check.id,
                                upload_dir=os.getenv(
                                    "UPLOAD_DIR",
                                    "./backend/uploads",
                                ),
                            )
                        except IssuerUnavailableError as browser_error:
                            _append_browser_evidence(
                                fetch_details,
                                browser_error,
                                requested_url=browser_url,
                                adapter=adapter.key,
                            )
                            signals.append(
                                {
                                    "code": "issuer_dates_unavailable",
                                    "severity": "info",
                                    "message": (
                                        "The Credly badge metadata was read, but its "
                                        f"date details were unavailable ({browser_error.reason})."
                                    ),
                                }
                            )
                        else:
                            _append_browser_evidence(
                                fetch_details,
                                browser_result,
                                requested_url=browser_url,
                                adapter=adapter.key,
                            )
                            not_found = (
                                browser_result.status == 404
                                or CredlyAdapter.is_explicit_not_found(
                                    browser_result.visible_text
                                )
                            )
                            if not_found:
                                issuer_result = IssuerRecord(
                                    found=False,
                                    credential_id=credential_id,
                                    extra={"method": "issuer_page"},
                                    source_url=browser_result.final_url,
                                    raw_excerpt=browser_result.visible_text[:2000],
                                )
                            else:
                                CredlyAdapter.apply_json_dates(
                                    issuer_result,
                                    browser_result.json_responses,
                                )
                if issuer_result is None and lookup_attempted and not lookup_unavailable:
                    signals.append(
                        {
                            "code": "issuer_lookup_unavailable",
                            "severity": "info",
                            "message": "The selected issuer adapter has no usable verification route for this credential.",
                        }
                    )
                elif isinstance(issuer_result, IssuerRecord) and issuer_result.source_url:
                    verification_url = issuer_result.source_url
            elif verification_url is None and credential_id is None:
                pass

        comparison_record = (
            issuer_result
            if isinstance(issuer_result, IssuerRecord) and issuer_result.found
            else None
        )
        comparison_certificate = {
            "person_name": certificate.person_name,
            "certificate_title": certificate.certificate_title,
            "organizer": certificate.organizer,
            "start_date": certificate.start_date,
            "end_date": certificate.end_date,
            "credential_id": credential_id,
        }
        comparison = compare_certificate_fields(
            comparison_certificate,
            comparison_record,
            account_name=user.full_name,
        )
        aws_certificate = bool(
            re.search(
                r"\b(?:aws|amazon web services)\b",
                " ".join(
                    value
                    for value in (
                        certificate.organizer or "",
                        certificate.certificate_title or "",
                        ocr_text or "",
                    )
                    if value
                ),
                flags=re.IGNORECASE,
            )
        )
        if (
            aws_certificate
            and getattr(adapter, "key", None) == "credly"
            and comparison_record is not None
        ):
            aws_issuer_matches = _apply_aws_credly_comparisons(
                comparison,
                comparison_record,
            )
            if not aws_issuer_matches:
                signals.append(
                    {
                        "code": "aws_issuer_mismatch",
                        "severity": "critical",
                        "message": (
                            "AWS credentials must be confirmed by a Credly record issued by "
                            "Amazon Web Services."
                        ),
                    }
                )
        record = issuer_result if isinstance(issuer_result, IssuerRecord) else None
        debug_details["issuer_fields"] = (
            {
                "holder_name": record.holder_name,
                "title": record.title,
                "issuer_org": record.issuer_org,
                "issue_date": record.issue_date,
                "expiry_date": record.expiry_date,
                "credential_id": record.credential_id,
            }
            if record is not None
            else {}
        )
        debug_details["comparisons"] = {
            key: {
                "match_level": value.get("match_level"),
                "score": value.get("score"),
            }
            for key, value in comparison.items()
        }
        signature = (
            check_pdf_signature(certificate.file_path)
            if media_type == "application/pdf"
            else SignatureCheckResult(
                present=False,
                intact=False,
                trusted=False,
            )
        )
        other_certificates = db.scalars(
            select(Certificate).where(
                Certificate.user_id != certificate.user_id,
                Certificate.credential_id.is_not(None),
            )
        ).all()
        signals.extend(
            collect_forensic_signals(
                evidence,
                person_name=certificate.person_name,
                credential_id=credential_id,
                user_id=certificate.user_id,
                other_certificates=other_certificates,
            )
        )
        verdict, confidence, method, summary = decide(
            evidence,
            issuer_result,
            comparison,
            signature,
            signals,
        )
        if time.monotonic() > deadline:
            raise TimeoutError("Authenticity verification exceeded its 45-second time budget.")

        check.verdict = verdict
        check.confidence = confidence
        check.method = method
        check.issuer_key = issuer_key
        check.credential_id = credential_id
        check.verification_url = verification_url
        check.issuer_record = _issuer_record_json(
            issuer_result if isinstance(issuer_result, IssuerRecord) else None
        )
        check.field_comparison = _field_comparison_json(comparison)
        check.debug_details = _json_safe(debug_details)
        check.signals = _json_safe(signals)
        check.summary = summary
        check.status = "completed"
        check.error = None
        check.checked_at = utc_now()

        certificate.credential_id = credential_id
        certificate.verification_url = verification_url
        _sync_certificate_authenticity_verdict(db, certificate)
        db.commit()
        db.refresh(check)
        return check
    except Exception as exc:
        logger.error(
            "Authenticity check failed certificate_id=%s error_type=%s",
            certificate_id,
            exc.__class__.__name__,
        )
        try:
            return _persist_failure(db, certificate_id, check.id, exc, debug_details)
        except Exception as persist_error:
            logger.error(
                "Unable to persist authenticity failure certificate_id=%s error_type=%s",
                certificate_id,
                persist_error.__class__.__name__,
            )
            raise


def recover_interrupted_authenticity_checks() -> int:
    """Mark checks left active by a previous process as failed and sync certificate badges."""
    from backend.database import SessionLocal

    db = SessionLocal()
    try:
        cutoff = utc_now() - timedelta(minutes=5)
        active_checks = db.scalars(
            select(CertificateAuthenticityCheck).where(
                CertificateAuthenticityCheck.status.in_(("queued", "running")),
                CertificateAuthenticityCheck.checked_at < cutoff,
            )
        ).all()
        affected_certificate_ids = {
            check.certificate_id for check in active_checks
        }
        for check in active_checks:
            check.verdict = "error"
            check.confidence = 0.0
            check.status = "failed"
            check.error = "Authenticity verification was interrupted by an application restart."
            check.summary = "Authenticity verification was interrupted and must be retried."

        certificate_ids = set(
            db.scalars(
                select(CertificateAuthenticityCheck.certificate_id).distinct()
            ).all()
        )
        for certificate_id in certificate_ids | affected_certificate_ids:
            certificate = db.get(Certificate, certificate_id)
            if certificate is not None:
                _sync_certificate_authenticity_verdict(db, certificate)

        db.commit()
        return len(active_checks)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
