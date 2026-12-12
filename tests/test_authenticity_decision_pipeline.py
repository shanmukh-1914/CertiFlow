from types import SimpleNamespace

import pytest

from backend.services.authenticity.evidence_extractor import (
    CertificateEvidence,
    CredentialIdCandidate,
)
from backend.services.authenticity.field_matcher import (
    compare_certificate_fields,
    compare_credential_id,
    compare_date,
    compare_name,
    compare_title,
)
from backend.services.authenticity.forensics import collect_forensic_signals
from backend.services.authenticity.issuers.base import (
    IssuerRecord,
    IssuerUnavailableError,
)
from backend.services.authenticity.verdict_engine import decide


def test_name_matching_handles_initials_reordering_and_indian_names() -> None:
    initials = compare_name("P. S. Ganesh", "Potlapalli Shanmukha Ganesh")
    reordered = compare_name(
        "Shanmukha Ganesh Potlapalli",
        "Potlapalli Shanmukha Ganesh",
    )
    diacritics = compare_name("Dr. José Álvarez", "Jose Alvarez")

    assert initials["match_level"] == "partial"
    assert reordered["match_level"] == "match"
    assert diacritics["match_level"] == "match"
    assert 0.0 <= initials["score"] <= 1.0


def test_title_matching_ignores_generic_certificate_wording() -> None:
    result = compare_title(
        "Certificate of Completion: Advanced Python",
        "Advanced Python",
    )

    assert result["match_level"] == "match"
    assert result["score"] == 1.0


def test_dates_allow_timezone_and_indian_day_first_variants() -> None:
    timezone_result = compare_date(
        "2025-01-01T22:30:00-05:00",
        "2025-01-02",
    )
    indian_date_result = compare_date("02/01/2025", "2025-01-02")

    assert timezone_result["match_level"] == "match"
    assert indian_date_result["match_level"] == "match"


def test_credential_ids_distinguish_exact_ocr_confusable_and_mismatch() -> None:
    exact = compare_credential_id("UC-1A2-B3", "uc1a2b3")
    probable = compare_credential_id("ABC-1O5", "ABC-105")
    mismatch = compare_credential_id("ABC-123", "XYZ-999")
    normalized_url = compare_credential_id(
        "http://example.edu/credentials/3732/?utm_source=certificate",
        "https://example.edu/credentials/3732",
    )

    assert exact["match_level"] == "match"
    assert probable["match_level"] == "probable_match"
    assert probable["score"] < 1.0
    assert mismatch["match_level"] == "mismatch"
    assert normalized_url["match_level"] == "match"


def test_compare_certificate_fields_maps_model_and_issuer_values() -> None:
    certificate = SimpleNamespace(
        person_name="Ada Lovelace",
        certificate_title="Analytical Engine",
        organizer="Example University",
        start_date="2025-01-02",
        end_date=None,
        credential_id="CRD-123",
    )
    issuer = IssuerRecord(
        found=True,
        holder_name="Ada Lovelace",
        title="Analytical Engine",
        issuer_org="Example University",
        issue_date="2025-01-02",
        credential_id="CRD123",
    )

    compared = compare_certificate_fields(certificate, issuer, "Ada Lovelace")

    assert compared["person_name"]["match_level"] == "match"
    assert compared["account_owner"]["match_level"] == "match"
    assert compared["issuer_org"]["match_level"] == "match"
    assert compared["credential_id"]["match_level"] == "match"
    assert compared["expiry_date"]["match_level"] == "missing"


def test_forensics_reports_metadata_text_layer_duplicates_and_image_only() -> None:
    evidence = CertificateEvidence(
        credential_ids=[
            CredentialIdCandidate("Credential ID", "ABC123", "ocr_text"),
            CredentialIdCandidate("Credential ID", "XYZ789", "pdf_text"),
        ],
        pdf_metadata={
            "producer": "Canva",
            "creationDate": "D:20250101090000Z",
            "modDate": "D:20250102090000Z",
            "incremental_updates": 2,
        },
        media_type="image/png",
        ocr_text="Name: Alice Lovelace\nCredential ID: ABC123",
        pdf_text="Name: Bob Byron\nCredential ID: XYZ789",
    )
    other_certificates = [
        SimpleNamespace(user_id=8, credential_id="abc-123"),
        SimpleNamespace(user_id=9, credential_id="OTHER-456"),
    ]

    signals = collect_forensic_signals(
        evidence,
        person_name="Alice Lovelace",
        credential_id="ABC-123",
        user_id=7,
        other_certificates=other_certificates,
    )
    codes = {signal["code"] for signal in signals}

    assert {
        "editing_software_producer",
        "pdf_modified_after_creation",
        "text_layer_mismatch",
        "duplicate_credential_id_other_user",
        "image_only_no_metadata",
    } == codes
    assert next(
        signal
        for signal in signals
        if signal["code"] == "duplicate_credential_id_other_user"
    )["severity"] == "critical"


def _matching_comparison() -> dict[str, dict[str, object]]:
    matched = {"match_level": "match", "score": 1.0}
    missing = {"match_level": "missing", "score": 0.0}
    return {
        "person_name": dict(matched),
        "certificate_title": dict(matched),
        "issuer_org": dict(matched),
        "issue_date": dict(matched),
        "expiry_date": dict(missing),
        "credential_id": dict(matched),
        "account_owner": dict(matched),
    }


def _official_record(found: bool = True) -> IssuerRecord:
    return IssuerRecord(
        found=found,
        holder_name="Ada Lovelace",
        title="Analytical Engine",
        issuer_org="Coursera",
        issue_date="2025-01-02",
        credential_id="CRD-123",
        source_url="https://www.coursera.org/verify/CRD-123",
    )


@pytest.mark.parametrize(
    ("scenario", "expected_verdict", "expected_method"),
    [
        ("trusted_signature", "unverifiable", "pdf_signature"),
        ("broken_signature", "likely_fake", "pdf_signature"),
        ("issuer_record_matches", "authentic", "issuer_page"),
        ("issuer_api_record_matches", "authentic", "issuer_api"),
        ("issuer_field_mismatch", "mismatch", "issuer_page"),
        ("issuer_org_mismatch", "mismatch", "issuer_page"),
        ("issuer_holder_mismatch", "mismatch", "issuer_page"),
        ("issuer_date_mismatch", "mismatch", "issuer_page"),
        ("official_record_not_found", "likely_fake", "issuer_page"),
        ("known_issuer_lookalike", "likely_fake", "none"),
        ("critical_forensic_signal", "suspicious", "forensics_only"),
        ("issuer_unavailable", "unverifiable", "none"),
        ("unknown_issuer_warning", "unverifiable", "none"),
        ("issuer_confirmed_warning", "unverifiable", "issuer_page"),
        ("no_identifier_or_url", "unverifiable", "none"),
        ("holder_not_account_owner", "mismatch", "issuer_page"),
        ("issuer_record_missing_fields", "unverifiable", "issuer_page"),
    ],
)
def test_verdict_engine_rule_table(
    scenario: str,
    expected_verdict: str,
    expected_method: str,
) -> None:
    evidence = CertificateEvidence()
    comparison = _matching_comparison()
    issuer_result: IssuerRecord | IssuerUnavailableError | None = None
    signature = {"present": False, "intact": False, "trusted": False}
    signals: list[dict[str, str]] = []

    if scenario == "trusted_signature":
        signature = {"present": True, "intact": True, "trusted": True}
    elif scenario == "broken_signature":
        signature = {"present": True, "intact": False, "trusted": False}
    elif scenario == "issuer_record_matches":
        issuer_result = _official_record()
    elif scenario == "issuer_api_record_matches":
        issuer_result = _official_record()
        issuer_result.extra["method"] = "issuer_api"
    elif scenario == "issuer_field_mismatch":
        issuer_result = _official_record()
        comparison["certificate_title"] = {
            "match_level": "mismatch",
            "score": 0.1,
        }
    elif scenario == "issuer_org_mismatch":
        issuer_result = _official_record()
        comparison["issuer_org"] = {
            "match_level": "mismatch",
            "score": 0.0,
        }
    elif scenario == "issuer_holder_mismatch":
        issuer_result = _official_record()
        comparison["person_name"] = {
            "match_level": "mismatch",
            "score": 0.0,
        }
    elif scenario == "issuer_date_mismatch":
        issuer_result = _official_record()
        comparison["issue_date"] = {
            "match_level": "mismatch",
            "score": 0.0,
        }
    elif scenario == "official_record_not_found":
        issuer_result = _official_record(found=False)
        evidence.credential_ids = [
            CredentialIdCandidate("Credential ID", "CRD-123", "ocr_text")
        ]
    elif scenario == "known_issuer_lookalike":
        evidence.urls = ["https://coursera-verify.example.net/CRD-123"]
        signals.append(
            {
                "code": "verification_url_not_official",
                "severity": "critical",
                "message": "The verification URL is not on an official host.",
            }
        )
    elif scenario == "critical_forensic_signal":
        signals.append(
            {
                "code": "duplicate_credential_id_other_user",
                "severity": "critical",
                "message": "The identifier was already used by another account.",
            }
        )
    elif scenario == "issuer_unavailable":
        issuer_result = IssuerUnavailableError("captcha")
    elif scenario == "unknown_issuer_warning":
        signals.append(
            {
                "code": "issuer_not_supported",
                "severity": "info",
                "message": "Issuer not supported yet.",
            }
        )
    elif scenario == "issuer_confirmed_warning":
        issuer_result = _official_record()
        comparison["certificate_title"] = {
            "match_level": "missing",
            "score": 0.0,
        }
        signals.append(
            {
                "code": "document_warning",
                "severity": "warning",
                "message": "Document metadata should be reviewed.",
            }
        )
    elif scenario == "holder_not_account_owner":
        issuer_result = _official_record()
        comparison["account_owner"] = {
            "match_level": "mismatch",
            "score": 0.0,
        }
    elif scenario == "issuer_record_missing_fields":
        issuer_result = _official_record()
        comparison["credential_id"] = {
            "match_level": "missing",
            "score": 0.0,
        }

    verdict, confidence, method, summary = decide(
        evidence,
        issuer_result,
        comparison,
        signature,
        signals,
    )

    assert verdict == expected_verdict, summary
    assert method == expected_method
    assert 0.0 <= confidence <= 1.0
    assert summary
    if scenario == "holder_not_account_owner":
        assert any(
            signal["code"] == "holder_not_account_owner"
            and signal["severity"] == "critical"
            for signal in signals
        )
