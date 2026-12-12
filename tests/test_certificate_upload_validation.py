"""Tests for strict certificate-only upload validation."""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base, get_db
from backend.main import app
from backend.models import Certificate
from backend.schemas import CertificateValidationAndExtractionResult, ExtractedCertificateFields
from backend.services.groq_service import GroqAPIError, GroqRateLimitError
from backend.services.ocr_service import ExtractionResult, TextExtractionError

VALID_PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
VALID_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    db_path = tmp_path / "test_validation.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        db = TestingSessionLocal()
        try:
            yield client, db, upload_dir
        finally:
            db.close()
    app.dependency_overrides.clear()
    engine.dispose()


def _register_and_login(client, email: str = "validator@example.com") -> str:
    reg = client.post(
        "/api/auth/register",
        json={
            "full_name": "Test User",
            "email": email,
            "password": "StrongPassword123!",
        },
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def _make_valid_result(title: str, category: str = "participation") -> CertificateValidationAndExtractionResult:
    return CertificateValidationAndExtractionResult(
        is_certificate=True,
        confidence=0.96,
        reason="Genuine certificate document.",
        extracted_fields=ExtractedCertificateFields(
            person_name="Test User",
            certificate_title=title,
            organizer="CertiFlow Academy",
            category=category,
        ),
    )


def _make_rejected_result(reason: str) -> CertificateValidationAndExtractionResult:
    return CertificateValidationAndExtractionResult(
        is_certificate=False,
        confidence=0.95,
        reason=reason,
        extracted_fields=None,
    )


def test_genuine_certificates_accepted(test_env):
    client, db_session, _upload_dir = test_env
    token = _register_and_login(client, "genuine@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    cases = [
        ("participation.png", VALID_PNG, "image/png", "Certificate of Participation", "participation"),
        ("achievement.png", VALID_PNG, "image/png", "Certificate of Achievement", "achievement"),
        ("course.pdf", VALID_PDF, "application/pdf", "Course Completion Certificate", "course"),
    ]

    for filename, content, mime, title, category in cases:
        with (
            patch(
                "backend.services.certificate_validation_service.extract_text_from_file",
                return_value=ExtractionResult(
                    text=f"{title} awarded to Test User by CertiFlow Academy",
                    method="tesseract_ocr",
                    page_count=1,
                    character_count=60,
                ),
            ),
            patch(
                "backend.services.certificate_validation_service.validate_and_extract_certificate_with_groq",
                return_value=_make_valid_result(title, category),
            ),
        ):
            resp = client.post(
                "/api/certificates/upload",
                headers=headers,
                files=[("files", (filename, content, mime))],
            )
        assert resp.status_code == 201
        data = resp.json()
        assert data["uploaded_count"] == 1
        assert data["certificates"][0]["certificate_title"] == title
        assert data["certificates"][0]["verification_status"] == "pending"
        assert data["rejected_files"] == []


def test_non_certificates_rejected_without_persisting(test_env):
    client, db_session, upload_dir = test_env
    token = _register_and_login(client, "reject@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    rejected_cases = [
        ("photo.png", VALID_PNG, "image/png", "", None, "normal photograph"),
        ("selfie.png", VALID_PNG, "image/png", "IMG_2026_selfie", _make_rejected_result("Selfie/portrait"), "selfie"),
        ("invoice.pdf", VALID_PDF, "application/pdf", "Invoice #1234 Total $50.00", _make_rejected_result("Invoice/receipt"), "invoice"),
        ("id_card.png", VALID_PNG, "image/png", "National ID Card DOB 1998", _make_rejected_result("ID card"), "id card"),
        ("screenshot.png", VALID_PNG, "image/png", "Settings > Wi-Fi > Connected", _make_rejected_result("Unrelated screenshot"), "screenshot"),
        ("notes.pdf", VALID_PDF, "application/pdf", "Chapter 1: Introduction to Algorithms", _make_rejected_result("Non-certificate PDF"), "non-certificate PDF"),
    ]

    for filename, content, mime, ocr_text, groq_result, _label in rejected_cases:
        with (
            patch(
                "backend.services.certificate_validation_service.extract_text_from_file",
                return_value=ExtractionResult(
                    text=ocr_text,
                    method="tesseract_ocr",
                    page_count=1,
                    character_count=len(ocr_text),
                ),
            ),
            patch(
                "backend.services.certificate_validation_service.validate_and_extract_certificate_with_groq",
                return_value=groq_result,
            ),
        ):
            resp = client.post(
                "/api/certificates/upload",
                headers=headers,
                files=[("files", (filename, content, mime))],
            )
        assert resp.status_code == 422
        assert "This file does not appear to be a certificate" in resp.json()["detail"]

    assert db_session.query(Certificate).count() == 0


def test_ocr_failure_and_groq_timeout_handled_safely(test_env):
    client, db_session, _upload_dir = test_env
    token = _register_and_login(client, "errors@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    with patch(
        "backend.services.certificate_validation_service.extract_text_from_file",
        side_effect=TextExtractionError("Corrupted image"),
    ):
        resp = client.post(
            "/api/certificates/upload",
            headers=headers,
            files=[("files", ("bad.png", VALID_PNG, "image/png"))],
        )
    assert resp.status_code == 422
    assert db_session.query(Certificate).count() == 0

    with (
        patch(
            "backend.services.certificate_validation_service.extract_text_from_file",
            return_value=ExtractionResult(
                text="Certificate of Completion",
                method="tesseract_ocr",
                page_count=1,
                character_count=25,
            ),
        ),
        patch(
            "backend.services.certificate_validation_service.validate_and_extract_certificate_with_groq",
            side_effect=GroqAPIError("Timeout"),
        ),
    ):
        resp = client.post(
            "/api/certificates/upload",
            headers=headers,
            files=[("files", ("timeout.png", VALID_PNG, "image/png"))],
        )
    assert resp.status_code == 503
    assert db_session.query(Certificate).count() == 0

    with (
        patch(
            "backend.services.certificate_validation_service.extract_text_from_file",
            return_value=ExtractionResult(
                text="Certificate of Completion",
                method="tesseract_ocr",
                page_count=1,
                character_count=25,
            ),
        ),
        patch(
            "backend.services.certificate_validation_service.validate_and_extract_certificate_with_groq",
            side_effect=GroqRateLimitError("Rate limit"),
        ),
    ):
        resp = client.post(
            "/api/certificates/upload",
            headers=headers,
            files=[("files", ("ratelimit.png", VALID_PNG, "image/png"))],
        )
    assert resp.status_code == 503
    assert db_session.query(Certificate).count() == 0


def test_multiple_upload_batch_handles_valid_and_invalid_independently(test_env):
    client, db_session, _upload_dir = test_env
    token = _register_and_login(client, "batch@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    ocr_side_effects = [
        ExtractionResult(text="Certificate of Participation", method="tesseract_ocr", page_count=1, character_count=28),
        ExtractionResult(text="Grocery Receipt Total $12.50", method="tesseract_ocr", page_count=1, character_count=28),
    ]
    groq_side_effects = [
        _make_valid_result("Certificate of Participation", "participation"),
        _make_rejected_result("Receipt"),
    ]

    with (
        patch("backend.services.certificate_validation_service.extract_text_from_file", side_effect=ocr_side_effects),
        patch("backend.services.certificate_validation_service.validate_and_extract_certificate_with_groq", side_effect=groq_side_effects),
    ):
        resp = client.post(
            "/api/certificates/upload",
            headers=headers,
            files=[
                ("files", ("valid.png", VALID_PNG, "image/png")),
                ("files", ("receipt.png", VALID_PNG, "image/png")),
            ],
        )

    assert resp.status_code == 201
    data = resp.json()
    assert data["uploaded_count"] == 1
    assert len(data["certificates"]) == 1
    assert len(data["rejected_files"]) == 1
    assert data["rejected_files"][0]["filename"] == "receipt.png"
    assert "1 file(s) rejected as not supported." in data["message"]
    assert db_session.query(Certificate).count() == 1


def test_upload_requires_authentication(test_env):
    client, _db_session, _upload_dir = test_env
    resp = client.post(
        "/api/certificates/upload",
        files=[("files", ("cert.png", VALID_PNG, "image/png"))],
    )
    assert resp.status_code == 401
