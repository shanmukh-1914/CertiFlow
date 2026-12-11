"""Collect forensic warning signals without assigning an authenticity verdict."""

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Protocol

from dateutil import parser as date_parser

from backend.services.authenticity.evidence_extractor import (
    CertificateEvidence,
    CredentialIdCandidate,
)
from backend.services.authenticity.field_matcher import (
    compare_credential_id,
    compare_name,
    normalize_credential_id,
)

_EDITING_SOFTWARE = (
    "photoshop",
    "gimp",
    "canva",
    "picsart",
    "ilovepdf",
)
_NAME_LABEL = re.compile(
    r"(?:awarded\s+to|presented\s+to|issued\s+to|this\s+certifies\s+that|name)"
    r"\s*[:\-]?\s*([^\r\n]{2,120})",
    re.IGNORECASE,
)
_NAME_TRAILING_TEXT = re.compile(
    r"\s+(?:has\s+(?:successfully\s+)?completed|successfully\s+completed|"
    r"for\s+the\s+completion\s+of)\b.*$",
    re.IGNORECASE,
)
# Small metadata timestamp jitter is common; larger gaps warrant a warning.
PDF_MODIFICATION_WARNING_THRESHOLD = timedelta(minutes=5)


class ExistingCertificate(Protocol):
    """Fields needed to detect a credential ID used by another account."""

    user_id: int
    credential_id: str | None


def _signal(code: str, severity: str, message: str) -> dict[str, str]:
    return {"code": code, "severity": severity, "message": message}


def _parse_pdf_date(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    cleaned = value.strip()
    if cleaned.startswith("D:"):
        cleaned = cleaned[2:]
    try:
        parsed = date_parser.parse(cleaned, fuzzy=True, default=datetime(2000, 1, 1))
    except (OverflowError, TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _name_candidate(text: str) -> str | None:
    match = _NAME_LABEL.search(text)
    if not match:
        return None
    candidate = _NAME_TRAILING_TEXT.split(match.group(1).strip(), maxsplit=1)[0]
    candidate = re.sub(r"\s+", " ", candidate).strip(" \t:;,.-")
    return candidate or None


def _ids_for_source(
    candidates: list[CredentialIdCandidate],
    source: str,
) -> list[str]:
    return [
        candidate.value
        for candidate in candidates
        if candidate.source == source and candidate.value
    ]


def collect_forensic_signals(
    evidence: CertificateEvidence,
    *,
    person_name: str | None = None,
    credential_id: str | None = None,
    user_id: int | None = None,
    other_certificates: Iterable[ExistingCertificate] = (),
    issuer_uses_own_generator: bool = False,
) -> list[dict[str, str]]:
    """Return metadata, text-layer, duplicate-ID, and image-only signals."""
    signals: list[dict[str, str]] = []
    metadata = evidence.pdf_metadata or {}
    producer = str(metadata.get("producer") or "")
    creator = str(metadata.get("creator") or "")
    software = f"{producer} {creator}".casefold()
    flagged_software = next(
        (name for name in _EDITING_SOFTWARE if name in software),
        None,
    )
    if flagged_software or (issuer_uses_own_generator and "microsoft word" in software):
        signals.append(
            _signal(
                "editing_software_producer",
                "warning",
                "PDF metadata names editing or document-generation software; this is a warning, not proof of alteration.",
            )
        )

    creation_date = _parse_pdf_date(metadata.get("creationDate"))
    modification_date = _parse_pdf_date(metadata.get("modDate"))
    incremental_updates = metadata.get("incremental_updates", 0)
    if isinstance(incremental_updates, int) and incremental_updates > 1:
        signals.append(
            _signal(
                "pdf_modified_after_creation",
                "warning",
                "The PDF contains multiple incremental updates.",
            )
        )
    if (
        creation_date is not None
        and modification_date is not None
        and modification_date - creation_date > PDF_MODIFICATION_WARNING_THRESHOLD
        and not any(signal["code"] == "pdf_modified_after_creation" for signal in signals)
    ):
        signals.append(
            _signal(
                "pdf_modified_after_creation",
                "warning",
                "The PDF modification date is meaningfully later than its creation date.",
            )
        )

    if evidence.ocr_text and evidence.pdf_text:
        ocr_name = _name_candidate(evidence.ocr_text) or person_name
        pdf_name = _name_candidate(evidence.pdf_text)
        names_disagree = (
            ocr_name is not None
            and pdf_name is not None
            and compare_name(ocr_name, pdf_name)["match_level"] == "mismatch"
        )
        ocr_ids = _ids_for_source(evidence.credential_ids, "ocr_text")
        pdf_ids = _ids_for_source(evidence.credential_ids, "pdf_text")
        ids_disagree = bool(
            ocr_ids
            and pdf_ids
            and not any(
                compare_credential_id(ocr_id, pdf_id)["match_level"]
                in {"match", "probable_match"}
                for ocr_id in ocr_ids
                for pdf_id in pdf_ids
            )
        )
        if names_disagree or ids_disagree:
            signals.append(
                _signal(
                    "text_layer_mismatch",
                    "warning",
                    "OCR text disagrees with the PDF text layer on the certificate holder or credential ID.",
                )
            )

    candidate_id = credential_id or next(
        (candidate.value for candidate in evidence.credential_ids if candidate.value),
        None,
    )
    normalized_id = normalize_credential_id(candidate_id)
    if normalized_id and user_id is not None:
        duplicate_found = any(
            certificate.user_id != user_id
            and normalize_credential_id(certificate.credential_id) == normalized_id
            for certificate in other_certificates
        )
        if duplicate_found:
            signals.append(
                _signal(
                    "duplicate_credential_id_other_user",
                    "critical",
                    "The same normalized credential ID is already associated with another user's certificate.",
                )
            )

    if (evidence.media_type or "").startswith("image/"):
        signals.append(
            _signal(
                "image_only_no_metadata",
                "info",
                "This image certificate has no PDF metadata or embedded signature evidence.",
            )
        )

    return signals
