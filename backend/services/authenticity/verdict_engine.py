"""Deterministic authenticity verdict rules based on issuer and signature evidence."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from rapidfuzz import fuzz

from backend.schemas import AuthenticityVerdict
from backend.services.authenticity.evidence_extractor import CertificateEvidence
from backend.services.authenticity.issuers.base import (
    IssuerRecord,
    IssuerUnavailableError,
)
from backend.services.authenticity.issuers.registry import get_allowlisted_hosts

_AUTHENTIC_LEVELS = {"match", "probable_match", "exact", "normalized"}
_LIKELY_FAKE_CONFIDENCE = 0.95


def _value(source: object, key: str, default: Any = None) -> Any:
    if isinstance(source, Mapping):
        return source.get(key, default)
    return getattr(source, key, default)


def _comparison_level(comparison: Mapping[str, Any], key: str) -> str:
    field = comparison.get(key)
    level = _value(field, "match_level", _value(field, "level", "missing"))
    return str(level).casefold()


def _comparison_score(comparison: Mapping[str, Any], key: str) -> float:
    field = comparison.get(key)
    try:
        return max(0.0, min(1.0, float(_value(field, "score", 0.0))))
    except (TypeError, ValueError):
        return 0.0


def _normalize_signals(signals: list[object]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for signal in signals:
        code = _value(signal, "code")
        severity = _value(signal, "severity")
        message = _value(signal, "message")
        if code and severity and message:
            normalized.append(
                {
                    "code": str(code),
                    "severity": str(severity).casefold(),
                    "message": str(message),
                }
            )
    return normalized


def _record_is_from_allowlisted_issuer(record: IssuerRecord | None) -> bool:
    if record is None or not record.source_url:
        return False
    try:
        parsed = urlsplit(record.source_url)
    except ValueError:
        return False
    host = (parsed.hostname or "").casefold().rstrip(".")
    return parsed.scheme.casefold() == "https" and host in get_allowlisted_hosts()


def _known_issuer_lookalike(urls: list[str]) -> bool:
    known_brands = (
        "coursera",
        "credly",
        "udemy",
        "nptel",
        "microsoft",
        "google",
        "accredible",
        "linkedin",
    )
    allowed_hosts = get_allowlisted_hosts()
    for url in urls:
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        host = (parsed.hostname or "").casefold().rstrip(".")
        if not host or host in allowed_hosts:
            continue
        labels = host.split(".")
        for brand in known_brands:
            if any(
                label == brand or fuzz.ratio(label, brand) >= 82
                for label in labels
            ):
                return True
            if brand in host:
                return True
    return False


def _evidence_urls(evidence: object) -> list[str]:
    urls = _value(evidence, "urls", [])
    result = [str(url) for url in urls if isinstance(url, str)] if urls else []
    verification_url = _value(evidence, "verification_url")
    if isinstance(verification_url, str) and verification_url not in result:
        result.append(verification_url)
    return result


def _evidence_credential_id(evidence: object) -> str | None:
    direct_value = _value(evidence, "credential_id")
    if isinstance(direct_value, str) and direct_value.strip():
        return direct_value.strip()
    candidates = _value(evidence, "credential_ids", [])
    for candidate in candidates or []:
        value = _value(candidate, "value")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _issuer_method(record: IssuerRecord | None) -> str:
    if record is not None:
        method = record.extra.get("method")
        if method in {"issuer_page", "issuer_api"}:
            return str(method)
        return "issuer_page"
    return "none"


def _score_average(comparison: Mapping[str, Any], keys: tuple[str, ...]) -> float:
    return sum(_comparison_score(comparison, key) for key in keys) / len(keys)


def _mismatch_fields(comparison: Mapping[str, Any]) -> list[str]:
    field_names = {
        "person_name": "holder name",
        "certificate_title": "certificate title",
        "issue_date": "issue date",
        "expiry_date": "expiry date",
        "credential_id": "credential ID",
    }
    return [
        display_name
        for key, display_name in field_names.items()
        if _comparison_level(comparison, key) == "mismatch"
    ]


def _append_owner_signal(signals: list[object]) -> None:
    if any(_value(signal, "code") == "holder_not_account_owner" for signal in signals):
        return
    signals.append(
        {
            "code": "holder_not_account_owner",
            "severity": "critical",
            "message": "The issuer's credential holder does not match the user's account name.",
        }
    )


def decide(
    evidence: CertificateEvidence | object,
    issuer_result: IssuerRecord | IssuerUnavailableError | None,
    comparison: Mapping[str, Any],
    signature: object,
    signals: list[object],
) -> tuple[AuthenticityVerdict, float, str, str]:
    """Apply issuer-first rules; confidence is a deterministic function of evidence.

    Issuer-confirmed confidence is ``0.78 + 0.19 * mean(field scores)`` (capped at
    0.97); mismatch confidence is ``0.70 + 0.28 * mean(1 - score)`` (capped at
    0.98). Trusted signatures score 0.99, issuer not-found/lookalike results 0.95,
    suspicious results 0.60–0.75, and unverifiable results 0.20–0.35.
    """
    signal_list = _normalize_signals(signals)
    issuer_record = issuer_result if isinstance(issuer_result, IssuerRecord) else None
    issuer_official = _record_is_from_allowlisted_issuer(issuer_record)
    issuer_found = bool(issuer_record and issuer_record.found and issuer_official)
    issuer_not_found = bool(
        issuer_record and not issuer_record.found and issuer_official
    )
    if issuer_record is not None and issuer_record.found and not issuer_official:
        signal_list.append(
            {
                "code": "issuer_record_source_not_official",
                "severity": "critical",
                "message": "The supplied issuer record did not come from an allowlisted HTTPS issuer host.",
            }
        )
        signals.append(signal_list[-1])

    owner_level = _comparison_level(comparison, "account_owner")
    if owner_level == "mismatch":
        _append_owner_signal(signals)
        signal_list = _normalize_signals(signals)

    signature_present = bool(_value(signature, "present", False))
    signature_intact = bool(_value(signature, "intact", False))
    signature_trusted = bool(_value(signature, "trusted", False))
    holder_match = _comparison_level(comparison, "person_name") in _AUTHENTIC_LEVELS
    owner_match = owner_level in _AUTHENTIC_LEVELS

    if signature_present and signature_intact and signature_trusted and holder_match and owner_match:
        return (
            "authentic",
            0.99,
            "pdf_signature",
            "A trusted digital signature is intact, and the certificate holder matches the printed and account names.",
        )

    if signature_present and not signature_intact:
        return (
            "likely_fake",
            0.97,
            "pdf_signature",
            "The PDF contains a digital signature whose integrity or permitted document coverage did not validate.",
        )

    if issuer_found and issuer_record is not None:
        if owner_level == "mismatch":
            owner_mismatch_confidence = min(
                0.98,
                0.70 + 0.28 * (1.0 - _comparison_score(comparison, "account_owner")),
            )
            return (
                "mismatch",
                owner_mismatch_confidence,
                _issuer_method(issuer_record),
                "The issuer has a record for this credential, but its holder does not match the user's account name.",
            )

        mismatches = _mismatch_fields(comparison)
        if mismatches:
            mismatched_keys = tuple(
                key
                for key in (
                    "person_name",
                    "certificate_title",
                    "issue_date",
                    "expiry_date",
                    "credential_id",
                )
                if _comparison_level(comparison, key) == "mismatch"
            )
            confidence = min(
                0.98,
                0.70
                + 0.28
                * sum(
                    1.0 - _comparison_score(comparison, key)
                    for key in mismatched_keys
                )
                / len(mismatched_keys),
            )
            fields = ", ".join(mismatches)
            return (
                "mismatch",
                confidence,
                _issuer_method(issuer_record),
                f"The issuer's official record disagrees with the certificate's {fields}.",
            )

        required_fields = ("credential_id", "person_name", "certificate_title")
        required_fields_match = all(
            _comparison_level(comparison, key) in _AUTHENTIC_LEVELS
            for key in required_fields
        )
        if required_fields_match and owner_match:
            confidence = min(
                0.97,
                0.78 + 0.19 * _score_average(comparison, required_fields),
            )
            issuer_name = issuer_record.issuer_org or "The issuer"
            credential_id = (
                issuer_record.credential_id or _evidence_credential_id(evidence)
            )
            credential_phrase = (
                f" for ID {credential_id}" if credential_id else ""
            )
            return (
                "authentic",
                confidence,
                _issuer_method(issuer_record),
                f"{issuer_name}'s official record{credential_phrase} matches the holder name and certificate title.",
            )

    urls = _evidence_urls(evidence)
    if issuer_not_found:
        identifier = issuer_record.credential_id if issuer_record else None
        identifier = identifier or _evidence_credential_id(evidence)
        target = f" for ID {identifier}" if identifier else ""
        issuer_name = (
            issuer_record.issuer_org if issuer_record and issuer_record.issuer_org else "The issuer"
        )
        return (
            "likely_fake",
            _LIKELY_FAKE_CONFIDENCE,
            _issuer_method(issuer_record),
            f"{issuer_name}'s official verification source returned no credential record{target}.",
        )

    has_lookalike_signal = any(
        signal["code"] == "verification_url_not_official" for signal in signal_list
    )
    if has_lookalike_signal and _known_issuer_lookalike(urls):
        return (
            "likely_fake",
            0.92,
            "none",
            "The printed verification URL imitates a known issuer but is not on an official allowlisted host.",
        )

    has_issuer_confirmation = issuer_found
    critical_signals = [
        signal for signal in signal_list if signal["severity"] == "critical"
    ]
    warning_signals = [
        signal for signal in signal_list if signal["severity"] == "warning"
    ]
    if critical_signals and not has_issuer_confirmation:
        return (
            "suspicious",
            0.75,
            "forensics_only",
            "Critical warning signals were found, but no official issuer record or trusted signature confirmed the credential.",
        )

    if issuer_found:
        if warning_signals or signal_list:
            return (
                "suspicious",
                0.65,
                _issuer_method(issuer_record),
                "An official issuer record was found, but one or more required fields could not be matched reliably.",
            )
        return (
            "unverifiable",
            0.35,
            _issuer_method(issuer_record),
            "An official issuer record was read, but there was not enough matching field data to confirm this certificate.",
        )

    if warning_signals:
        summary = (
            "Issuer verification was unavailable or unknown, and warning signals were found; "
            "no authenticity conclusion can be made."
        )
        confidence = 0.60
    elif isinstance(issuer_result, IssuerUnavailableError):
        summary = (
            "The issuer verification page could not be read, so this certificate could not be verified."
        )
        confidence = 0.20
    elif not _evidence_credential_id(evidence) and not urls:
        summary = (
            "No credential ID or official verification URL was available to check this certificate."
        )
        confidence = 0.20
    else:
        if signal_list:
            summary = (
                "No reviewed issuer source or trusted digital signature was available; "
                "non-critical document signals are recorded but do not establish authenticity."
            )
        else:
            summary = (
                "No reviewed issuer source or trusted digital signature was available to verify this certificate."
            )
        confidence = 0.25
    has_forensic_signals = any(
        signal["code"]
        not in {
            "unknown_issuer_domain",
            "issuer_unavailable",
            "issuer_lookup_unavailable",
        }
        for signal in signal_list
    )
    method = (
        "forensics_only"
        if has_forensic_signals or warning_signals
        else "pdf_signature"
        if signature_present
        else "none"
    )
    return "suspicious" if warning_signals else "unverifiable", confidence, method, summary
