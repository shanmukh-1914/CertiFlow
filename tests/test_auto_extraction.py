import uuid
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.database import SessionLocal
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate

init_db()
client = TestClient(app)


def _register_and_login() -> str:
    email = f"auto_ext_{uuid.uuid4().hex[:8]}@example.com"
    reg = client.post(
        "/api/auth/register",
        json={"full_name": "Auto Ext User", "email": email, "password": "StrongPass123!"},
    )
    assert reg.status_code in (200, 201)
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def test_upload_triggers_background_extraction_and_persists_fields(monkeypatch):
    from backend.routes import certificates as cert_routes

    def fake_ocr(_path):
        return SimpleNamespace(text="CERTIFICATE OF PARTICIPATION\nPresented to: Alexander Wright")

    def fake_groq(_text):
        return SimpleNamespace(
            person_name="Alexander Wright",
            certificate_title="Certificate of Participation",
            organizer=None,
            start_date="2026-10-02",
            end_date=None,
            duration=None,
            category="Participation",
            additional_details={"certificate_number": "CERT-2026-001"},
        )

    monkeypatch.setattr(cert_routes, "extract_text_from_file", fake_ocr)
    monkeypatch.setattr(cert_routes, "extract_certificate_fields_with_groq", fake_groq)

    token = _register_and_login()
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    res = client.post(
        "/api/certificates/upload",
        files=[("files", ("sample.pdf", pdf_bytes, "application/pdf"))],
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 201
    cert_id = res.json()["certificates"][0]["id"]

    # TestClient executes FastAPI BackgroundTasks before returning response
    get_res = client.get(
        f"/api/certificates/{cert_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert get_res.status_code == 200
    data = get_res.json()
    assert data["verification_status"] == "pending"
    assert data["extraction_status"] == "completed"
    assert data["person_name"] == "Alexander Wright"
    assert data["certificate_title"] == "Certificate of Participation"
    assert data["category"] == "Participation"
    assert data["additional_details"] == {"certificate_number": "CERT-2026-001"}


def test_background_extraction_failure_records_failed_status_without_verifying(monkeypatch):
    from backend.routes import certificates as cert_routes

    def failing_ocr(_path):
        raise RuntimeError("OCR engine unavailable")

    monkeypatch.setattr(cert_routes, "extract_text_from_file", failing_ocr)

    token = _register_and_login()
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    res = client.post(
        "/api/certificates/upload",
        files=[("files", ("fail.pdf", pdf_bytes, "application/pdf"))],
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 201
    cert_id = res.json()["certificates"][0]["id"]

    db = SessionLocal()
    try:
        cert = db.query(Certificate).filter(Certificate.id == cert_id).first()
        assert cert.verification_status == "pending"
        assert cert.extraction_status == "failed"
        assert "OCR engine unavailable" in (cert.extraction_error or "")
    finally:
        db.close()



def test_batch_concurrent_extraction_isolates_records_and_skips_completed(monkeypatch):
    from backend.routes import certificates as cert_routes

    calls = []

    def fake_ocr(path):
        return SimpleNamespace(text=f"OCR:{path}")

    def fake_groq(text):
        calls.append(text)
        idx = len(calls)
        return SimpleNamespace(
            person_name=f"Person {idx}",
            certificate_title=f"Title {idx}",
            organizer="Org",
            start_date="2026-10-02",
            end_date=None,
            duration=None,
            category="Workshop",
            additional_details={"batch_idx": str(idx)},
        )

    monkeypatch.setattr(cert_routes, "extract_text_from_file", fake_ocr)
    monkeypatch.setattr(cert_routes, "extract_certificate_fields_with_groq", fake_groq)

    token = _register_and_login()
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    res = client.post(
        "/api/certificates/upload",
        files=[
            ("files", ("c1.pdf", pdf_bytes, "application/pdf")),
            ("files", ("c2.pdf", pdf_bytes, "application/pdf")),
            ("files", ("c3.pdf", pdf_bytes, "application/pdf")),
        ],
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 201
    ids = [c["id"] for c in res.json()["certificates"]]
    assert len(ids) == 3

    for cid in ids:
        g = client.get(f"/api/certificates/{cid}", headers={"Authorization": f"Bearer {token}"})
        assert g.status_code == 200
        assert g.json()["extraction_status"] == "completed"
        assert g.json()["verification_status"] == "pending"

    count_before = len(calls)
    cert_routes._extract_single_certificate(ids[0])
    assert len(calls) == count_before  # skipped because extraction_status == "completed"


def test_details_endpoint_blocks_pending_and_rejected_with_403(monkeypatch):
    from backend.services import certificate_service

    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", lambda *a, **kw: None)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", lambda *a, **kw: None)

    token = _register_and_login()
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    up = client.post(
        "/api/certificates/upload",
        files=[("files", ("gate.pdf", pdf_bytes, "application/pdf"))],
        headers={"Authorization": f"Bearer {token}"},
    )
    cert_id = up.json()["certificates"][0]["id"]
    headers = {"Authorization": f"Bearer {token}"}

    # Pending -> 403
    r1 = client.get(f"/api/certificates/{cert_id}/details", headers=headers)
    assert r1.status_code == 403
    assert "not approved yet" in r1.json()["detail"].lower()

    # Rejected -> 403
    client.put(
        f"/api/certificates/{cert_id}/review",
        json={"person_name": "Alice", "certificate_title": "Gate Cert", "verification_status": "rejected"},
        headers=headers,
    )
    r2 = client.get(f"/api/certificates/{cert_id}/details", headers=headers)
    assert r2.status_code == 403

    # Verified -> 200
    client.put(
        f"/api/certificates/{cert_id}/review",
        json={"person_name": "Alice", "certificate_title": "Gate Cert", "verification_status": "verified"},
        headers=headers,
    )
    r3 = client.get(f"/api/certificates/{cert_id}/details", headers=headers)
    assert r3.status_code == 200
    assert r3.json()["verification_status"] == "verified"


def test_rename_certificate_persists_custom_display_name_and_enforces_ownership():
    token_a = _register_and_login()
    token_b = _register_and_login()
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"

    up = client.post(
        "/api/certificates/upload",
        files=[("files", ("original_name.pdf", pdf_bytes, "application/pdf"))],
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert up.status_code == 201
    cert_id = up.json()["certificates"][0]["id"]
    orig_title = up.json()["certificates"][0]["certificate_title"]

    # Empty name -> 422
    bad_empty = client.patch(
        f"/api/certificates/{cert_id}/rename",
        json={"custom_display_name": "   "},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert bad_empty.status_code == 422

    # Too long -> 422
    bad_long = client.patch(
        f"/api/certificates/{cert_id}/rename",
        json={"custom_display_name": "X" * 151},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert bad_long.status_code == 422

    # Another user -> 403/404
    other_user = client.patch(
        f"/api/certificates/{cert_id}/rename",
        json={"custom_display_name": "Hacked Name"},
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert other_user.status_code in (403, 404)

    # Valid rename
    ok = client.patch(
        f"/api/certificates/{cert_id}/rename",
        json={"custom_display_name": "  AWS Cloud Practitioner  "},
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["custom_display_name"] == "AWS Cloud Practitioner"
    assert body["certificate_title"] == orig_title  # original title preserved

    # Persists on GET
    fetched = client.get(
        f"/api/certificates/{cert_id}",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert fetched.status_code == 200
    assert fetched.json()["custom_display_name"] == "AWS Cloud Practitioner"
    assert fetched.json()["certificate_title"] == orig_title


def test_single_verified_certificate_export_uses_custom_name_and_enforces_security(monkeypatch):
    from backend.services import certificate_service

    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", lambda *a, **kw: None)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", lambda *a, **kw: None)

    token_a = _register_and_login()
    token_b = _register_and_login()
    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
    up = client.post(
        "/api/certificates/upload",
        files=[("files", ("orig.pdf", pdf_bytes, "application/pdf"))],
        headers={"Authorization": f"Bearer {token_a}"},
    )
    cert_id = up.json()["certificates"][0]["id"]
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Pending -> 403
    assert client.get(f"/api/certificates/export/csv?certificate_id={cert_id}", headers=headers_a).status_code == 403

    # Approve and rename
    client.put(
        f"/api/certificates/{cert_id}/review",
        json={
            "person_name": "Elena",
            "certificate_title": "Certificate of Participation",
            "additional_details": {"program": "Data Management"},
            "verification_status": "verified",
        },
        headers=headers_a,
    )
    client.patch(
        f"/api/certificates/{cert_id}/rename",
        json={"custom_display_name": "My Data Management Certificate"},
        headers=headers_a,
    )

    # Cross-user -> 403/404
    assert client.get(f"/api/certificates/export/pdf?certificate_id={cert_id}", headers=headers_b).status_code in (403, 404)

    for fmt, ctype in [
        ("csv", "text/csv"),
        ("xlsx", "spreadsheetml.sheet"),
        ("pdf", "application/pdf"),
    ]:
        r = client.get(f"/api/certificates/export/{fmt}?certificate_id={cert_id}", headers=headers_a)
        assert r.status_code == 200
        assert ctype in r.headers["content-type"]
        assert f"My_Data_Management_Certificate.{fmt}" in r.headers["content-disposition"]
        if fmt == "csv":
            text = r.content.decode("utf-8-sig")
            assert "My Data Management Certificate" in text
            assert "Certificate of Participation" in text
            assert "Data Management" in text
