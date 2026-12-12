"""Shared pytest fixtures for CertiFlow test suite."""

import os
import tempfile

# Force isolated SQLite during pytest collection before backend.database/backend.main are imported.
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(tempfile.gettempdir(), 'certiflow_pytest.db')}"

import pytest

from backend.schemas import ExtractedCertificateFields
from backend.services.rate_limit_service import reset_rate_limits


@pytest.fixture(autouse=True)
def _reset_rate_limits_between_tests() -> None:
    """Reset in-memory rate-limit buckets between tests so tests remain isolated."""
    reset_rate_limits()


@pytest.fixture(autouse=True)
def _disable_automatic_authenticity_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep unrelated tests independent of issuer verification background work."""
    monkeypatch.setenv("AUTHENTICITY_ENABLED", "false")


@pytest.fixture(autouse=True)
def _prevent_unmocked_background_extraction(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevent API uploads from reaching OCR/Groq unless a test explicitly mocks them."""
    extraction_tests = {
        "test_upload_triggers_background_extraction_and_persists_fields",
        "test_background_extraction_failure_records_failed_status_without_verifying",
        "test_batch_concurrent_extraction_isolates_records_and_skips_completed",
    }
    if (
        request.path.name == "test_auto_extraction.py"
        and request.node.name in extraction_tests
    ):
        return

    monkeypatch.setattr(
        "backend.routes.certificates._run_batch_extraction",
        lambda _certificate_ids: None,
    )


@pytest.fixture(autouse=True)
def _bypass_upload_content_validation_for_unrelated_tests(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allow dummy PDF/PNG fixtures in non-validation test modules without weakening production validation."""
    if request.path.name == "test_certificate_upload_validation.py" or request.path.name.startswith(
        ("test_authenticity_", "test_issuer_")
    ):
        return

    def _fake_validate(content: bytes, extension: str):
        return (
            "Certificate of Participation awarded to Test User",
            ExtractedCertificateFields(),
        )

    monkeypatch.setattr(
        "backend.services.certificate_service.validate_certificate_content",
        _fake_validate,
    )
