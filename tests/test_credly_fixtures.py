"""Fixture-backed Credly parsing and AWS-specific verdict tests."""

from pathlib import Path

import pytest

from backend.services.authenticity.evidence_extractor import CertificateEvidence
from backend.services.authenticity.field_matcher import compare_certificate_fields
from backend.services.authenticity.issuers.adapters import CredlyAdapter
from backend.services.authenticity.issuers.base import (
    IssuerRecord,
    IssuerUnavailableError,
)
from backend.services.authenticity.safe_fetch import FetchHTTPError, FetchResult
from backend.services.authenticity.service import _apply_aws_credly_comparisons
from backend.services.authenticity.signature_checker import SignatureCheckResult
from backend.services.authenticity.verdict_engine import decide

FIXTURES = Path(__file__).parent / "fixtures" / "issuers" / "credly"
AWS_BADGE_URL = (
    "https://www.credly.com/badges/fe41e3d0-8eae-49f8-ad37-7da283d8c39a/public_url"
)
ICF_BADGE_URL = (
    "https://www.credly.com/badges/64a171e7-02d5-4a18-a28a-91ab24983a7b/public_url"
)


def _fixture_response(
    url: str,
    filename: str,
    json_responses: tuple[object, ...] = (),
) -> FetchResult:
    html = (FIXTURES / filename).read_text(encoding="utf-8")
    return FetchResult(
        final_url=url,
        status=200,
        content_type="text/html",
        text=html,
        bytes=html.encode("utf-8"),
        json_responses=json_responses,
    )


def test_aws_credly_fixture_and_json_dates_produce_authentic_verdict() -> None:
    expected_name = "Potlapalli Shanmukha Ganesh"
    issued_at = "2024-06-20T00:00:00Z"
    expires_at = "2027-06-20T00:00:00Z"
    json_responses = (
        {
            "badge": {
                "issued_at": issued_at,
                "expires_at": expires_at,
            }
        },
    )
    record = CredlyAdapter().lookup(
        AWS_BADGE_URL,
        lambda requested_url: _fixture_response(
            requested_url,
            "AWS Certified Cloud Practitioner - Credly.html",
            json_responses,
        ),
    )

    assert record is not None
    assert record.found is True
    assert record.holder_name == expected_name
    assert record.title == "AWS Certified Cloud Practitioner"
    assert record.issuer_org == "Amazon Web Services Training and Certification"
    assert record.issue_date == issued_at
    assert record.expiry_date == expires_at

    comparison = compare_certificate_fields(
        {
            "person_name": expected_name,
            "certificate_title": "AWS Certified Cloud Practitioner",
            "organizer": "Amazon Web Services",
            "start_date": "2024-06-20",
            "end_date": "2027-06-20",
            "credential_id": CredlyAdapter.credential_id_from_url(AWS_BADGE_URL),
        },
        record,
        account_name=expected_name,
    )
    assert _apply_aws_credly_comparisons(comparison, record) is True
    verdict, _, _, _ = decide(
        CertificateEvidence(urls=[AWS_BADGE_URL]),
        record,
        comparison,
        SignatureCheckResult(present=False, intact=False, trusted=False),
        [],
    )

    assert verdict == "authentic"


def test_icf_credly_fixture_keeps_its_own_record_fields() -> None:
    record = CredlyAdapter().lookup(
        ICF_BADGE_URL,
        lambda requested_url: _fixture_response(requested_url, "valid.html"),
    )

    assert record is not None
    assert record.found is True
    assert record.title == "Professional Certified Coach (PCC)"
    assert record.issuer_org == "International Coaching Federation"
    assert record.holder_name == "Ellen Ostrow"


def test_credly_unable_to_verify_fixture_is_not_treated_as_not_found() -> None:
    with pytest.raises(IssuerUnavailableError) as error:
        CredlyAdapter().lookup(
            "https://www.credly.com/badges/altered-badge-id/public_url",
            lambda requested_url: _fixture_response(requested_url, "Credly.html"),
        )

    comparison = compare_certificate_fields(
        {
            "person_name": "Potlapalli Shanmukha Ganesh",
            "certificate_title": "AWS Certified Cloud Practitioner",
        },
        None,
        account_name="Potlapalli Shanmukha Ganesh",
    )
    verdict, _, _, _ = decide(
        CertificateEvidence(),
        error.value,
        comparison,
        SignatureCheckResult(present=False, intact=False, trusted=False),
        [],
    )

    assert verdict == "unverifiable"


def test_mocked_credly_404_is_likely_fake_without_live_network() -> None:
    url = "https://www.credly.com/badges/altered-badge-id/public_url"

    def not_found(requested_url: str) -> FetchResult:
        raise FetchHTTPError(
            "Issuer returned HTTP 404.",
            status=404,
            final_url=requested_url,
        )

    record = CredlyAdapter().lookup(url, not_found)
    assert record is not None
    assert record.found is False

    comparison = compare_certificate_fields(
        {
            "person_name": "Potlapalli Shanmukha Ganesh",
            "certificate_title": "AWS Certified Cloud Practitioner",
            "credential_id": "altered-badge-id",
        },
        record,
        account_name="Potlapalli Shanmukha Ganesh",
    )
    verdict, _, _, _ = decide(
        CertificateEvidence(urls=[url]),
        record,
        comparison,
        SignatureCheckResult(present=False, intact=False, trusted=False),
        [],
    )

    assert verdict == "likely_fake"
