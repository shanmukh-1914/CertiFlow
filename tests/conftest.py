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
