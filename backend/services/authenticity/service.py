"""Orchestrate issuer-backed authenticity checks and persist their evidence."""

import logging
import math
import os
import re
import time
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Certificate, CertificateAuthenticityCheck, User, utc_now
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
    FetchTimeoutError,
    safe_get,
)
from backend.services.authenticity.signature_checker import (
    SignatureCheckResult,
    check_pdf_signature,
)
from backend.services.authenticity.verdict_engine import decide

logger = logging.getLogger(__name__)
TOTAL_TIMEOUT_SECONDS = 45.0
MAX_FETCH_TIMEOUT_SECONDS = 10.0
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


def _credential_id_from_evidence(evidence: CertificateEvidence) -> str | None:
    for candidate in evidence.credential_ids:
        if candidate.value.strip():
            return candidate.value.strip()
    return None


def _normalize_url(value: Any) -> str | None:
    if value is None:
        return None
    candidate = str(value).strip()
    if not candidate:
        return None
    return candidate


def _field_comparison_json(comparison: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return _json_safe(comparison)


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
    db.commit()
    db.refresh(check)
    return check


def _persist_failure(
    db: Session,
    certificate_id: int,
    check_id: int,
    error: Exception,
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
    check.checked_at = utc_now()
    certificate = db.get(Certificate, certificate_id)
    if certificate is not None:
        certificate.authenticity_verdict = "error"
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
        credential_id = (
            (credential_id_override or "").strip()
            or _credential_id_from_evidence(evidence)
            or certificate.credential_id
        )
        verification_url = (
            _normalize_url(url_override)
            or _normalize_url(certificate.verification_url)
            or (evidence.urls[0] if evidence.urls else None)
        )
        if verification_url and verification_url not in evidence.urls:
            evidence.urls.append(verification_url)

        adapter = find_adapter(verification_url, evidence, ocr_text)
        signals: list[dict[str, str]] = []
        issuer_result: IssuerRecord | IssuerUnavailableError | None = None
        issuer_key = adapter.key if adapter is not None else None
        lookup_attempted = False
        lookup_unavailable = False

        if adapter is None:
            if verification_url or credential_id:
                signals.append(unmatched_issuer_signal(verification_url))
        else:
            if verification_url is None and credential_id is not None:
                verification_url = adapter.build_verification_url(credential_id)

            if verification_url or credential_id:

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
                    return safe_get(
                        url,
                        max_bytes=max_fetch_bytes,
                        timeout=timeout,
                    )

                try:
                    lookup_target = verification_url or credential_id
                    lookup_attempted = True
                    issuer_result = adapter.lookup(lookup_target, fetch_issuer)
                except IssuerUnavailableError as exc:
                    lookup_unavailable = True
                    issuer_result = exc
                    reason = re.sub(r"[^a-zA-Z0-9 _-]", "", exc.reason)[:80]
                    signals.append(
                        {
                            "code": "issuer_unavailable",
                            "severity": "info",
                            "message": f"The official issuer record could not be read ({reason or 'unavailable'}).",
                        }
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
            "start_date": certificate.start_date,
            "end_date": certificate.end_date,
            "credential_id": credential_id,
        }
        comparison = compare_certificate_fields(
            comparison_certificate,
            comparison_record,
            account_name=user.full_name,
        )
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
        check.signals = _json_safe(signals)
        check.summary = summary
        check.status = "completed"
        check.error = None
        check.checked_at = utc_now()

        certificate.authenticity_verdict = verdict
        certificate.credential_id = credential_id
        certificate.verification_url = verification_url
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
            return _persist_failure(db, certificate_id, check.id, exc)
        except Exception as persist_error:
            logger.error(
                "Unable to persist authenticity failure certificate_id=%s error_type=%s",
                certificate_id,
                persist_error.__class__.__name__,
            )
            raise
