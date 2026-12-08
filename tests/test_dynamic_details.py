"""Tests for Dynamic Certificate Details System (additional_details, Groq, review, migration)."""

import json
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate
from backend.services.groq_service import extract_certificate_fields_with_groq

VALID_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def _mock_groq_client(payload: dict):
    class FakeCompletions:
        def create(self, **_kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))]
            )

    return SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))


def test_groq_extracts_dynamic_additional_details_for_different_types() -> None:
    """Groq extraction preserves common fields and extracts certificate-specific details."""
    internship_payload = {
        "person_name": "Ada Lovelace",
        "certificate_title": "Software Engineering Internship",
        "organizer": "Acme Tech",
        "start_date": "2026-01-01",
        "end_date": "2026-03-01",
        "duration": "2 months",
        "category": "Internship",
        "additional_details": {
            "company_name": "Acme Tech",
            "internship_role": "Backend Intern",
            "skills": ["Python", "FastAPI"],
            "person_name": "Should be stripped as duplicate common field",
            "empty_field": "",
        },
    }
    res = extract_certificate_fields_with_groq(
        "Internship certificate for Ada Lovelace",
        client=_mock_groq_client(internship_payload),
    )
    assert res.category == "Internship"
    assert res.additional_details == {
        "company_name": "Acme Tech",
        "internship_role": "Backend Intern",
        "skills": "Python, FastAPI",
    }

    cert_payload = {
        "person_name": "Grace Hopper",
        "certificate_title": "Cloud Architect Associate",
        "organizer": "CloudProvider",
        "start_date": None,
        "end_date": None,
        "duration": None,
        "category": "Professional Certification",
        "additional_details": {
            "credential_id": "CERT-998877",
            "issue_date": "2026-02-15",
            "expiry_date": "N/A",
        },
    }
    res2 = extract_certificate_fields_with_groq(
        "Cloud Architect Associate CERT-998877",
        client=_mock_groq_client(cert_payload),
    )
    assert res2.additional_details == {
        "credential_id": "CERT-998877",
        "issue_date": "2026-02-15",
    }


@pytest.fixture()
def dynamic_api_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    """Isolated DB + upload dir for dynamic review persistence and ownership tests."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-dynamic-32b")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    from backend.services import certificate_service

    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", lambda *_a, **_kw: None)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", lambda *_a, **_kw: None)

    db_file = tmp_path / "test_dynamic.db"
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
            yield client, testing_session_local
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def test_review_persists_additional_details_and_enforces_ownership(
    dynamic_api_env: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Review endpoint saves additional_details JSON and blocks non-owners."""
    client, session_factory = dynamic_api_env

    client.post(
        "/api/auth/register",
        json={"full_name": "Alice", "email": "alice@example.com", "password": "StrongPassword1!"},
    )
    token_a = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword1!"},
    ).json()["access_token"]

    client.post(
        "/api/auth/register",
        json={"full_name": "Bob", "email": "bob@example.com", "password": "StrongPassword1!"},
    )
    token_b = client.post(
        "/api/auth/login",
        json={"email": "bob@example.com", "password": "StrongPassword1!"},
    ).json()["access_token"]

    up_res = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[("files", ("cert.pdf", VALID_PDF_BYTES, "application/pdf"))],
    )
    cert_id = up_res.json()["certificates"][0]["id"]

    # Non-owner cannot review
    assert (
        client.put(
            f"/api/certificates/{cert_id}/review",
            headers={"Authorization": f"Bearer {token_b}"},
            json={
                "person_name": "Alice",
                "certificate_title": "Workshop",
                "verification_status": "verified",
            },
        ).status_code
        == 403
    )

    # Owner approves with additional_details
    rev_res = client.put(
        f"/api/certificates/{cert_id}/review",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "person_name": "Alice",
            "certificate_title": "AWS Solutions Architect",
            "organizer": "AWS",
            "category": "Professional Certification",
            "additional_details": {
                "credential_id": "AWS-12345",
                "issue_date": "2026-03-01",
            },
            "verification_status": "verified",
        },
    )
    assert rev_res.status_code == 200
    body = rev_res.json()
    assert body["additional_details"] == {
        "credential_id": "AWS-12345",
        "issue_date": "2026-03-01",
    }

    with session_factory() as db:
        stored = db.get(Certificate, cert_id)
        assert stored is not None
        assert stored.additional_details == {
            "credential_id": "AWS-12345",
            "issue_date": "2026-03-01",
        }


def test_safe_migration_adds_additional_details_without_data_loss(tmp_path: Path) -> None:
    """init_db safely adds additional_details to legacy certificates tables."""
    db_file = tmp_path / "legacy_certs.db"
    legacy_engine = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)

    try:
        with legacy_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY,
                        full_name VARCHAR(255) NOT NULL,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        token_version INTEGER NOT NULL DEFAULT 0,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE certificates (
                        id INTEGER PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        person_name VARCHAR(255) NOT NULL,
                        certificate_title VARCHAR(255) NOT NULL,
                        file_path VARCHAR(500) NOT NULL,
                        verification_status VARCHAR(50) NOT NULL,
                        created_at DATETIME NOT NULL,
                        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "INSERT INTO users (id, full_name, email, password_hash, token_version, created_at) "
                    "VALUES (1, 'Legacy', 'legacy@example.com', 'hash', 0, '2026-01-01 00:00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO certificates (id, user_id, person_name, certificate_title, file_path, verification_status, created_at) "
                    "VALUES (1, 1, 'Legacy', 'Old Cert', 'backend/uploads/old.pdf', 'verified', '2026-01-01 00:00:00')"
                )
            )

        init_db(legacy_engine)

        cert_cols = {col["name"] for col in inspect(legacy_engine).get_columns("certificates")}
        assert "additional_details" in cert_cols

        with legacy_engine.connect() as conn:
            row = conn.execute(
                text("SELECT certificate_title, additional_details FROM certificates WHERE id = 1")
            ).fetchone()
            assert row == ("Old Cert", None)
    finally:
        legacy_engine.dispose()

