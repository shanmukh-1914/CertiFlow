"""Deterministic comparisons between certificate fields and issuer records."""

import re
import unicodedata
from datetime import date, datetime, timezone
from typing import Any

from dateutil import parser as date_parser
from rapidfuzz import fuzz

from backend.services.authenticity.evidence_extractor import normalize_verification_url
from backend.services.authenticity.issuers.base import IssuerRecord

# Require strong token-set similarity for a full fuzzy match; initials remain partial.
NAME_MATCH_THRESHOLD = 0.92
# Keep plausible but incomplete name matches distinct from mismatches.
NAME_PARTIAL_THRESHOLD = 0.72
# Titles tolerate slightly more wording variation than names.
TITLE_MATCH_THRESHOLD = 0.90
TITLE_PARTIAL_THRESHOLD = 0.72

_NAME_TITLES = {"mr", "mrs", "ms", "miss", "dr"}
_TITLE_FILLER = {"certificate", "of", "completion"}
_OCR_ID_CONFUSABLES = str.maketrans(
    {
        "o": "0",
        "i": "1",
        "l": "1",
        "s": "5",
        "b": "8",
    }
)


def _normalized_tokens(value: str, *, remove_titles: bool = False) -> list[str]:
    """Normalize Unicode text without discarding non-Latin letters."""
    decomposed = unicodedata.normalize("NFKD", value).casefold()
    characters: list[str] = []
    for character in decomposed:
        if unicodedata.category(character) == "Mn":
            continue
        characters.append(character if character.isalnum() else " ")
    tokens = "".join(characters).split()
    if remove_titles:
        while tokens and tokens[0].rstrip(".") in _NAME_TITLES:
            tokens.pop(0)
    return tokens


def _field_result(
    certificate_value: Any,
    issuer_value: Any,
    match_level: str,
    score: float,
) -> dict[str, Any]:
    """Return a schema-compatible field comparison with a normalized score."""
    return {
        "certificate_value": certificate_value,
        "issuer_value": issuer_value,
        "match_level": match_level,
        "score": max(0.0, min(1.0, score)),
    }


def _missing_result(certificate_value: Any, issuer_value: Any) -> dict[str, Any]:
    return _field_result(certificate_value, issuer_value, "missing", 0.0)


def _initials_match(shorter: list[str], longer: list[str]) -> bool:
    """Recognize initials while requiring every short-form token to be accounted for."""
    if len(shorter) < 2 or len(shorter) > len(longer):
        return False

    used: set[int] = set()
    saw_initial = False
    for token in shorter:
        match_index = next(
            (
                index
                for index, candidate in enumerate(longer)
                if index not in used and candidate == token
            ),
            None,
        )
        if match_index is None and len(token) == 1:
            match_index = next(
                (
                    index
                    for index, candidate in enumerate(longer)
                    if index not in used and candidate.startswith(token)
                ),
                None,
            )
            saw_initial = match_index is not None
        if match_index is None:
            return False
        used.add(match_index)
    return saw_initial


def compare_name(certificate_value: str | None, issuer_value: str | None) -> dict[str, Any]:
    """Compare names, preserving initials and reordered names as non-mismatches."""
    if not certificate_value or not issuer_value:
        return _missing_result(certificate_value, issuer_value)

    certificate_tokens = _normalized_tokens(certificate_value, remove_titles=True)
    issuer_tokens = _normalized_tokens(issuer_value, remove_titles=True)
    if not certificate_tokens or not issuer_tokens:
        return _missing_result(certificate_value, issuer_value)

    certificate_set = set(certificate_tokens)
    issuer_set = set(issuer_tokens)
    score = fuzz.token_set_ratio(
        " ".join(certificate_tokens),
        " ".join(issuer_tokens),
    ) / 100.0
    if certificate_set == issuer_set:
        return _field_result(certificate_value, issuer_value, "match", 1.0)

    if _initials_match(certificate_tokens, issuer_tokens) or _initials_match(
        issuer_tokens,
        certificate_tokens,
    ):
        return _field_result(certificate_value, issuer_value, "partial", score)

    if score >= NAME_MATCH_THRESHOLD and len(certificate_set) == len(issuer_set):
        return _field_result(certificate_value, issuer_value, "match", score)
    if score >= NAME_PARTIAL_THRESHOLD:
        return _field_result(certificate_value, issuer_value, "partial", score)
    return _field_result(certificate_value, issuer_value, "mismatch", score)


def compare_title(certificate_value: str | None, issuer_value: str | None) -> dict[str, Any]:
    """Compare course or credential titles while ignoring generic certificate wording."""
    if not certificate_value or not issuer_value:
        return _missing_result(certificate_value, issuer_value)

    certificate_tokens = [
        token
        for token in _normalized_tokens(certificate_value)
        if token not in _TITLE_FILLER
    ]
    issuer_tokens = [
        token
        for token in _normalized_tokens(issuer_value)
        if token not in _TITLE_FILLER
    ]
    if not certificate_tokens or not issuer_tokens:
        certificate_tokens = _normalized_tokens(certificate_value)
        issuer_tokens = _normalized_tokens(issuer_value)
    if not certificate_tokens or not issuer_tokens:
        return _missing_result(certificate_value, issuer_value)

    score = fuzz.token_set_ratio(
        " ".join(certificate_tokens),
        " ".join(issuer_tokens),
    ) / 100.0
    if set(certificate_tokens) == set(issuer_tokens):
        return _field_result(certificate_value, issuer_value, "match", 1.0)
    if score >= TITLE_MATCH_THRESHOLD and len(set(certificate_tokens)) == len(
        set(issuer_tokens)
    ):
        return _field_result(certificate_value, issuer_value, "match", score)
    if score >= TITLE_PARTIAL_THRESHOLD:
        return _field_result(certificate_value, issuer_value, "partial", score)
    return _field_result(certificate_value, issuer_value, "mismatch", score)


def _as_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return value
    elif isinstance(value, str):
        try:
            parsed = date_parser.isoparse(value)
        except ValueError:
            parsed = date_parser.parse(value, dayfirst=True, fuzzy=False)
    else:
        raise TypeError("Date values must be date, datetime, or string.")

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc)
    return parsed.date()


def compare_date(
    certificate_value: date | datetime | str | None,
    issuer_value: date | datetime | str | None,
) -> dict[str, Any]:
    """Compare dates exactly, allowing one day for timezone and date-only differences."""
    if certificate_value is None or issuer_value is None:
        return _missing_result(certificate_value, issuer_value)

    try:
        certificate_date = _as_date(certificate_value)
        issuer_date = _as_date(issuer_value)
    except (OverflowError, TypeError, ValueError):
        return _field_result(certificate_value, issuer_value, "mismatch", 0.0)

    day_difference = abs((certificate_date - issuer_date).days)
    if day_difference == 0:
        return _field_result(certificate_value, issuer_value, "match", 1.0)
    if day_difference == 1:
        return _field_result(certificate_value, issuer_value, "match", 0.95)
    return _field_result(certificate_value, issuer_value, "mismatch", 0.0)


def normalize_credential_id(value: str | None) -> str:
    """Remove separators and case differences from credential identifiers."""
    if not value:
        return ""
    value = normalize_verification_url(value) or value
    return re.sub(r"[\s\-\u2010-\u2015]+", "", value).casefold()


def compare_credential_id(
    certificate_value: str | None,
    issuer_value: str | None,
) -> dict[str, Any]:
    """Compare IDs exactly, or mark OCR-confusable characters as probable matches."""
    if not certificate_value or not issuer_value:
        return _missing_result(certificate_value, issuer_value)

    certificate_id = normalize_credential_id(certificate_value)
    issuer_id = normalize_credential_id(issuer_value)
    if certificate_id == issuer_id:
        return _field_result(certificate_value, issuer_value, "match", 1.0)
    if certificate_id.translate(_OCR_ID_CONFUSABLES) == issuer_id.translate(
        _OCR_ID_CONFUSABLES
    ):
        return _field_result(certificate_value, issuer_value, "probable_match", 0.92)
    return _field_result(certificate_value, issuer_value, "mismatch", 0.0)


def _get_value(source: object, name: str, fallback: str | None = None) -> Any:
    if isinstance(source, dict):
        value = source.get(name)
        return source.get(fallback) if value is None and fallback else value
    value = getattr(source, name, None)
    return getattr(source, fallback, None) if value is None and fallback else value


def compare_certificate_fields(
    certificate: object,
    issuer_record: IssuerRecord | None,
    account_name: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Compare the certificate, issuer record, and account owner by field."""
    issuer = issuer_record or IssuerRecord(found=False)
    certificate_name = _get_value(certificate, "person_name")
    certificate_title = _get_value(certificate, "certificate_title")
    certificate_issue_date = _get_value(certificate, "start_date", "issue_date")
    certificate_expiry_date = _get_value(certificate, "end_date", "expiry_date")
    certificate_id = _get_value(certificate, "credential_id")
    certificate_issuer = _get_value(certificate, "organizer", "issuer_org")

    return {
        "person_name": compare_name(certificate_name, issuer.holder_name),
        "certificate_title": compare_title(certificate_title, issuer.title),
        "issuer_org": compare_title(certificate_issuer, issuer.issuer_org),
        "issue_date": compare_date(certificate_issue_date, issuer.issue_date),
        "expiry_date": compare_date(certificate_expiry_date, issuer.expiry_date),
        "credential_id": compare_credential_id(certificate_id, issuer.credential_id),
        "account_owner": compare_name(issuer.holder_name, account_name),
    }
