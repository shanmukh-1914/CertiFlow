"""Unit and endpoint tests for Phase 8 Groq AI structured certificate extraction."""

import json
from collections.abc import Generator
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import fitz
import httpx
import pytest
from fastapi.testclient import TestClient
from groq import APIConnectionError, AuthenticationError, RateLimitError
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate
from backend.services import groq_service
from backend.services.groq_service import (
    EmptyCertificateTextError,
    GroqAPIError,
    GroqAuthenticationError,
    GroqConfigurationError,
    GroqMalformedResponseError,
    GroqRateLimitError,
    extract_certificate_fields_with_groq,
)


def _mock_groq_client(content: str | None = None, side_effect: Exception | None = None):
    """Build a lightweight fake Groq client returning a canned completion or raising an error."""

    class FakeCompletions:
        def create(self, **_kwargs):
            if side_effect is not None:
                raise side_effect
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
            )

    return SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))


def test_extract_structured_fields_success(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valid Groq JSON output should be parsed and validated into ExtractedCertificateFields."""
    monkeypatch.setenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    payload = {
        "person_name": "Ada Lovelace",
        "certificate_title": "Applied AI Systems Workshop",
        "organizer": "Analytical Institute",
        "start_date": "2026-01-10",
        "end_date": "2026-01-15",
        "duration": "5 days",
        "category": "workshop",
    }
    client = _mock_groq_client(content=json.dumps(payload))

    result = extract_certificate_fields_with_groq(
        "Certificate awarded to Ada Lovelace for Applied AI Systems Workshop.",
        client=client,
    )

    assert result.person_name == "Ada Lovelace"
    assert result.certificate_title == "Applied AI Systems Workshop"
    assert result.organizer == "Analytical Institute"
    assert result.start_date == date(2026, 1, 10)
    assert result.end_date == date(2026, 1, 15)
    assert result.duration == "5 days"
    assert result.category == "Workshop"


def test_missing_or_unclear_fields_return_none() -> None:
    """Missing or placeholder fields should normalize cleanly to None without inventing data."""
    payload = {
        "person_name": "Grace Hopper",
        "certificate_title": "Compiler Symposium",
        "organizer": "N/A",
        "start_date": "",
        "end_date": None,
        "duration": "null",
        "category": None,
    }
    client = _mock_groq_client(content=f"```json\n{json.dumps(payload)}\n```")

    result = extract_certificate_fields_with_groq("Grace Hopper - Compiler Symposium", client=client)

    assert result.person_name == "Grace Hopper"
    assert result.certificate_title == "Compiler Symposium"
    assert result.organizer is None
    assert result.start_date is None
    assert result.end_date is None
    assert result.duration is None
    assert result.category is None


def test_invalid_category_and_malformed_json_raise_error() -> None:
    """Invalid categories or malformed JSON from AI must raise GroqMalformedResponseError."""
    bad_category_client = _mock_groq_client(
        content=json.dumps({"person_name": "Ada", "category": "UnknownCategory"})
    )
    with pytest.raises(GroqMalformedResponseError):
        extract_certificate_fields_with_groq("Sample text", client=bad_category_client)

    bad_json_client = _mock_groq_client(content="{not valid json")
    with pytest.raises(GroqMalformedResponseError):
        extract_certificate_fields_with_groq("Sample text", client=bad_json_client)


def test_empty_text_and_missing_api_key_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty text and unconfigured GROQ_API_KEY should raise clear domain errors."""
    with pytest.raises(EmptyCertificateTextError):
        extract_certificate_fields_with_groq("   \n\t  ")

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(GroqConfigurationError):
        extract_certificate_fields_with_groq("Valid certificate text")


def test_groq_sdk_error_handling() -> None:
    """Authentication, rate-limit, and connection errors should map to safe domain exceptions."""
    dummy_request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    auth_response = httpx.Response(401, request=dummy_request)
    rate_response = httpx.Response(429, request=dummy_request)

    auth_client = _mock_groq_client(
        side_effect=AuthenticationError("Invalid key gsk_secret", response=auth_response, body=None)
    )
    with pytest.raises(GroqAuthenticationError) as auth_exc:
        extract_certificate_fields_with_groq("Certificate text", client=auth_client)
    assert "gsk_secret" not in str(auth_exc.value)

    rate_client = _mock_groq_client(
        side_effect=RateLimitError("Rate limit", response=rate_response, body=None)
    )
    with pytest.raises(GroqRateLimitError):
        extract_certificate_fields_with_groq("Certificate text", client=rate_client)

    conn_client = _mock_groq_client(side_effect=APIConnectionError(request=dummy_request))
    with pytest.raises(GroqAPIError):
        extract_certificate_fields_with_groq("Certificate text", client=conn_client)


@pytest.fixture()
def ai_api_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session], Path], None, None]:
    """Provide isolated DB, upload dir, and TestClient for /extract-ai endpoint tests."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-ai-api-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    db_file = tmp_path / "test_ai_api.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}", echo=False)
    init_db(test_engine)

    testing_session_local = sessionmaker(
        bind=test_engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def override_get_db() -> Generator[Session, None, None]:
        session = testing_session_local()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client, testing_session_local, tmp_path
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def test_extract_ai_endpoint_keeps_pending_status_and_does_not_overwrite_db(
    ai_api_env: tuple[TestClient, sessionmaker[Session], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/certificates/{id}/extract-ai returns AI fields without auto-verifying."""
    client, session_factory, tmp_dir = ai_api_env

    client.post(
        "/api/auth/register",
        json={"full_name": "Ada Lovelace", "email": "ada@example.com", "password": "StrongPassword1!"},
    )
    token = client.post(
        "/api/auth/login",
        json={"email": "ada@example.com", "password": "StrongPassword1!"},
    ).json()["access_token"]

    pdf_path = tmp_dir / "fdp_cert.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Certificate of Participation\nAda Lovelace attended National FDP on Cloud Computing",
        fontsize=12,
    )
    doc.save(pdf_path)
    doc.close()

    up_res = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", ("fdp_cert.pdf", pdf_path.read_bytes(), "application/pdf"))],
    )
    assert up_res.status_code == 201
    cert_id = up_res.json()["certificates"][0]["id"]

    mock_extracted = {
        "person_name": "Ada Lovelace",
        "certificate_title": "National FDP on Cloud Computing",
        "organizer": "National Tech University",
        "start_date": "2026-02-01",
        "end_date": "2026-02-05",
        "duration": "5 days",
        "category": "FDP",
    }
    monkeypatch.setattr(
        groq_service,
        "Groq",
        lambda **_kwargs: _mock_groq_client(content=json.dumps(mock_extracted)),
    )
    monkeypatch.setenv("GROQ_API_KEY", "gsk_mocked_test_key")

    ai_res = client.post(
        f"/api/certificates/{cert_id}/extract-ai",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert ai_res.status_code == 200
    body = ai_res.json()
    assert body["verification_status"] == "pending"
    assert body["extraction_method"] in {"pymupdf", "cached"}
    assert body["extracted_data"]["category"] == "FDP"
    assert body["extracted_data"]["organizer"] == "National Tech University"

    with session_factory() as db:
        stored = db.get(Certificate, cert_id)
        assert stored is not None
        assert stored.verification_status == "pending"
        assert stored.certificate_title == "fdp_cert.pdf"

