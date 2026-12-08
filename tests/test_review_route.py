"""Route tests for Phase 9 Step 2: PUT /api/certificates/{certificate_id}/review."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.services import certificate_service

VALID_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


@pytest.fixture()
def review_api_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Provide an isolated SQLite DB, upload directory, and TestClient."""
    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", lambda *_a, **_kw: None)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", lambda *_a, **_kw: None)
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-review-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    db_file = tmp_path / "test_review_route.db"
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
            yield client
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def _create_user_and_cert(client: TestClient, full_name: str, email: str) -> tuple[str, int]:
    client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": "StrongPassword1!"},
    )
    token = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    ).json()["access_token"]

    up_res = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", ("cert.pdf", VALID_PDF_BYTES, "application/pdf"))],
    )
    assert up_res.status_code == 201
    return token, up_res.json()["certificates"][0]["id"]


def test_review_approve_and_reject_success(review_api_env: TestClient) -> None:
    """Owner can approve and reject a certificate and receive all updated metadata fields."""
    client = review_api_env
    token, cert_id = _create_user_and_cert(client, "Ada Lovelace", "ada@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    approve_res = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada Lovelace",
            "certificate_title": "Applied AI Systems Workshop",
            "organizer": "Analytical Institute",
            "start_date": "2026-04-01",
            "end_date": "2026-04-05",
            "duration": "5 days",
            "category": "Workshop",
            "verification_status": "verified",
        },
    )
    assert approve_res.status_code == 200
    approved = approve_res.json()
    assert approved["id"] == cert_id
    assert approved["person_name"] == "Ada Lovelace"
    assert approved["certificate_title"] == "Applied AI Systems Workshop"
    assert approved["organizer"] == "Analytical Institute"
    assert approved["start_date"] == "2026-04-01"
    assert approved["end_date"] == "2026-04-05"
    assert approved["duration"] == "5 days"
    assert approved["category"] == "Workshop"
    assert approved["verification_status"] == "verified"

    reject_res = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada Lovelace",
            "certificate_title": "Applied AI Systems Workshop",
            "organizer": "",
            "start_date": "",
            "end_date": "",
            "duration": "",
            "category": "",
            "verification_status": "rejected",
        },
    )
    assert reject_res.status_code == 200
    rejected = reject_res.json()
    assert rejected["verification_status"] == "rejected"
    assert rejected["organizer"] is None
    assert rejected["start_date"] is None
    assert rejected["category"] is None


def test_review_auth_ownership_and_missing_certificate(review_api_env: TestClient) -> None:
    """Review route must enforce JWT auth (401), ownership (403), and existence (404)."""
    client = review_api_env
    _, cert_a_id = _create_user_and_cert(client, "Alice", "alice@example.com")
    token_b, _ = _create_user_and_cert(client, "Bob", "bob@example.com")

    payload = {
        "person_name": "Alice",
        "certificate_title": "Test Cert",
        "verification_status": "verified",
    }

    assert client.put(f"/api/certificates/{cert_a_id}/review", json=payload).status_code == 401
    assert (
        client.put(
            f"/api/certificates/{cert_a_id}/review",
            headers={"Authorization": f"Bearer {token_b}"},
            json=payload,
        ).status_code
        == 403
    )
    assert (
        client.put(
            "/api/certificates/99999/review",
            headers={"Authorization": f"Bearer {token_b}"},
            json=payload,
        ).status_code
        == 404
    )


def test_review_rejects_invalid_status_and_invalid_dates(review_api_env: TestClient) -> None:
    """Invalid verification_status or end_date < start_date must return 422."""
    client = review_api_env
    token, cert_id = _create_user_and_cert(client, "Ada", "ada@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    bad_status = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada",
            "certificate_title": "Cert",
            "verification_status": "pending",
        },
    )
    assert bad_status.status_code == 422

    bad_dates = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada",
            "certificate_title": "Cert",
            "start_date": "2026-06-10",
            "end_date": "2026-06-01",
            "verification_status": "verified",
        },
    )
    assert bad_dates.status_code == 422

