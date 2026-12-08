import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate, User

init_db()
client = TestClient(app)


def _register_and_login(email: str, password: str = "StrongPass123!") -> str:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": "Analytics User", "email": email, "password": password},
    )
    assert reg.status_code in (200, 201)
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def test_analytics_requires_authentication():
    res = client.get("/api/certificates/analytics")
    assert res.status_code == 401


def test_analytics_empty_and_user_isolation():
    suffix = uuid.uuid4().hex[:8]
    email_a = f"analytics_a_{suffix}@example.com"
    email_b = f"analytics_b_{suffix}@example.com"
    token_a = _register_and_login(email_a)
    token_b = _register_and_login(email_b)

    empty_res = client.get(
        "/api/certificates/analytics",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert empty_res.status_code == 200
    empty_data = empty_res.json()
    assert empty_data["total_certificates"] == 0
    assert empty_data["verified_certificates"] == 0
    assert empty_data["pending_certificates"] == 0
    assert empty_data["rejected_certificates"] == 0
    assert empty_data["recent_certificates"] == []

    db = SessionLocal()
    try:
        user_a = db.query(User).filter(User.email == email_a).first()
        user_b = db.query(User).filter(User.email == email_b).first()
        now = datetime.now(timezone.utc)

        certs_a = [
            Certificate(
                user_id=user_a.id,
                file_path=f"uploads/a_{i}.pdf",
                certificate_title=f"Cert A {i}",
                person_name="Alice",
                category="Workshop" if i < 2 else "Internship",
                verification_status="verified" if i < 2 else ("pending" if i == 2 else "rejected"),
                created_at=now - timedelta(days=i),
            )
            for i in range(6)
        ]
        cert_b = Certificate(
            user_id=user_b.id,
            file_path="uploads/b_0.pdf",
            certificate_title="Secret Cert B",
            person_name="Bob",
            category="FDP",
            verification_status="verified",
            created_at=now,
        )
        db.add_all(certs_a + [cert_b])
        db.commit()
    finally:
        db.close()

    res_a = client.get(
        "/api/certificates/analytics",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert res_a.status_code == 200
    data_a = res_a.json()

    assert data_a["total_certificates"] == 6
    assert data_a["verified_certificates"] == 2
    assert data_a["pending_certificates"] == 1
    assert data_a["rejected_certificates"] == 3

    assert len(data_a["recent_certificates"]) == 5
    titles_a = [c["certificate_title"] for c in data_a["recent_certificates"]]
    assert "Secret Cert B" not in titles_a
    assert titles_a[0] == "Cert A 0"


def test_analytics_reflects_review_reject_and_approve(monkeypatch):
    from backend.services import certificate_service

    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", lambda *a, **kw: None)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", lambda *a, **kw: None)

    suffix = uuid.uuid4().hex[:8]
    email = f"analytics_review_{suffix}@example.com"
    token = _register_and_login(email)

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == email).first()
        cert = Certificate(
            user_id=user.id,
            file_path="uploads/review_sync.pdf",
            certificate_title="Review Sync Cert",
            person_name="Alice",
            category="Workshop",
            verification_status="pending",
            created_at=datetime.now(timezone.utc),
        )
        db.add(cert)
        db.commit()
        db.refresh(cert)
        cert_id = cert.id
    finally:
        db.close()

    headers = {"Authorization": f"Bearer {token}"}

    # Reject the pending certificate
    rej_res = client.put(
        f"/api/certificates/{cert_id}/review",
        json={"person_name": "Alice", "certificate_title": "Review Sync Cert", "verification_status": "rejected"},
        headers=headers,
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["verification_status"] == "rejected"

    analytics_after_reject = client.get("/api/certificates/analytics", headers=headers).json()
    assert analytics_after_reject["pending_certificates"] == 0
    assert analytics_after_reject["rejected_certificates"] == 1
    assert analytics_after_reject["recent_certificates"][0]["verification_status"] == "rejected"

    # Approve the rejected certificate
    app_res = client.put(
        f"/api/certificates/{cert_id}/review",
        json={"person_name": "Alice", "certificate_title": "Review Sync Cert", "verification_status": "verified"},
        headers=headers,
    )
    assert app_res.status_code == 200
    assert app_res.json()["verification_status"] == "verified"

    analytics_after_approve = client.get("/api/certificates/analytics", headers=headers).json()
    assert analytics_after_approve["rejected_certificates"] == 0
    assert analytics_after_approve["verified_certificates"] == 1
    assert analytics_after_approve["recent_certificates"][0]["verification_status"] == "verified"
