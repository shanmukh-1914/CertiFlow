"""Automated tests for Certificate upload validation, authentication, ownership, listing, and deletion."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate
from backend.routes import certificates as certificate_routes
from backend.services.certificate_service import MAX_UPLOAD_FILE_SIZE_BYTES

VALID_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
VALID_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"


@pytest.fixture()
def cert_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session], Path], None, None]:
    """Provide an isolated SQLite DB, upload directory, and FastAPI TestClient."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-certs-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    db_file = tmp_path / "test_certs.db"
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
            yield client, testing_session_local, upload_dir
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def _create_user_token(client: TestClient, full_name: str, email: str) -> str:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def test_certificate_endpoints_require_authentication(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    """All certificate endpoints must reject unauthenticated requests with 401."""
    client, _, _ = cert_env

    assert (
        client.post(
            "/api/certificates/upload",
            files=[("files", ("sample.pdf", VALID_PDF_BYTES, "application/pdf"))],
        ).status_code
        == 401
    )
    assert client.get("/api/certificates/").status_code == 401
    assert client.get("/api/certificates/1").status_code == 401
    assert client.delete("/api/certificates/1").status_code == 401


def test_upload_multiple_valid_certificates_and_unique_storage(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    """Authenticated users can upload multiple PDF, JPG, JPEG, and PNG certificates."""
    client, session_factory, upload_dir = cert_env
    token = _create_user_token(client, "Ada Lovelace", "ada@example.com")

    response = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token}"},
        files=[
            ("files", ("degree_cert.pdf", VALID_PDF_BYTES, "application/pdf")),
            ("files", ("workshop_badge.jpeg", VALID_JPEG_BYTES, "image/jpeg")),
            ("files", ("hackathon_award.png", VALID_PNG_BYTES, "image/png")),
        ],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["uploaded_count"] == 3
    assert len(body["certificates"]) == 3
    assert {item["filename"] for item in body["certificates"]} == {
        "degree_cert.pdf",
        "workshop_badge.jpeg",
        "hackathon_award.png",
    }
    assert all(item["verification_status"] == "pending" for item in body["certificates"])

    with session_factory() as db:
        rows = db.scalars(select(Certificate)).all()
        assert len(rows) == 3
        stored_paths = [Path(row.file_path) for row in rows]
        assert len({p.name for p in stored_paths}) == 3
        for path in stored_paths:
            assert path.exists()
            assert path.parent == upload_dir.resolve()
            assert path.name not in {"degree_cert.pdf", "workshop_badge.jpeg", "hackathon_award.png"}


def test_upload_validation_rejects_invalid_type_signature_empty_and_oversized(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    """Invalid extensions, mismatched signatures, empty files, and >10 MB files must be rejected."""
    client, session_factory, upload_dir = cert_env
    token = _create_user_token(client, "Ada Lovelace", "ada@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    bad_ext = client.post(
        "/api/certificates/upload",
        headers=headers,
        files=[("files", ("notes.txt", b"plain text", "text/plain"))],
    )
    assert bad_ext.status_code == 400

    spoofed_pdf = client.post(
        "/api/certificates/upload",
        headers=headers,
        files=[("files", ("fake.pdf", b"not actually a pdf", "application/pdf"))],
    )
    assert spoofed_pdf.status_code == 400

    empty_pdf = client.post(
        "/api/certificates/upload",
        headers=headers,
        files=[("files", ("empty.pdf", b"", "application/pdf"))],
    )
    assert empty_pdf.status_code == 400

    oversized_payload = b"%PDF-1.4\n" + (b"0" * MAX_UPLOAD_FILE_SIZE_BYTES)
    oversized = client.post(
        "/api/certificates/upload",
        headers=headers,
        files=[("files", ("huge.pdf", oversized_payload, "application/pdf"))],
    )
    assert oversized.status_code == 413

    assert list(upload_dir.iterdir()) == []
    with session_factory() as db:
        assert db.scalars(select(Certificate)).all() == []


def test_exe_upload_is_rejected(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, _, _ = cert_env
    token = _create_user_token(client, "Ada Lovelace", "exe@example.com")

    response = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", ("payload.exe", b"MZ executable", "application/octet-stream"))],
    )

    assert response.status_code == 400


def test_list_get_and_cross_user_ownership_isolation(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    """Users can list and fetch only their own certificates and receive 403 for others."""
    client, _, _ = cert_env
    token_a = _create_user_token(client, "Alice", "alice@example.com")
    token_b = _create_user_token(client, "Bob", "bob@example.com")

    up_a = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[
            ("files", ("alice_1.pdf", VALID_PDF_BYTES, "application/pdf")),
            ("files", ("alice_2.jpg", VALID_JPEG_BYTES, "image/jpeg")),
        ],
    )
    assert up_a.status_code == 201
    cert_a_id = up_a.json()["certificates"][0]["id"]

    up_b = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token_b}"},
        files=[("files", ("bob_1.png", VALID_PNG_BYTES, "image/png"))],
    )
    assert up_b.status_code == 201

    list_a = client.get("/api/certificates/", headers={"Authorization": f"Bearer {token_a}"})
    assert list_a.status_code == 200
    assert len(list_a.json()) == 2
    assert {item["filename"] for item in list_a.json()} == {"alice_1.pdf", "alice_2.jpg"}

    list_b = client.get("/api/certificates/", headers={"Authorization": f"Bearer {token_b}"})
    assert list_b.status_code == 200
    assert len(list_b.json()) == 1
    assert list_b.json()[0]["filename"] == "bob_1.png"

    own_detail = client.get(
        f"/api/certificates/{cert_a_id}",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert own_detail.status_code == 200
    assert own_detail.json()["id"] == cert_a_id

    cross_detail = client.get(
        f"/api/certificates/{cert_a_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert cross_detail.status_code == 403

    missing_detail = client.get(
        "/api/certificates/99999",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert missing_detail.status_code == 404


def test_user_b_cannot_access_any_certificate_id_route_for_user_a(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _ = cert_env
    token_a = _create_user_token(client, "Alice", "route-owner@example.com")
    token_b = _create_user_token(client, "Bob", "route-non-owner@example.com")
    upload = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[("files", ("owned.pdf", VALID_PDF_BYTES, "application/pdf"))],
    )
    assert upload.status_code == 201
    certificate_id = upload.json()["certificates"][0]["id"]

    monkeypatch.setattr(certificate_routes, "authenticity_enabled", lambda: True)
    monkeypatch.setattr(
        certificate_routes,
        "_run_authenticity_check_background",
        lambda *_args, **_kwargs: None,
    )
    expected_routes = {
        ("/api/certificates/{certificate_id}", "GET"),
        ("/api/certificates/{certificate_id}/details", "GET"),
        ("/api/certificates/{certificate_id}/file", "GET"),
        ("/api/certificates/{certificate_id}/thumbnail", "GET"),
        ("/api/certificates/{certificate_id}/rename", "PATCH"),
        ("/api/certificates/{certificate_id}", "DELETE"),
        ("/api/certificates/{certificate_id}/review", "PUT"),
        ("/api/certificates/{certificate_id}/authenticity/verify", "POST"),
        ("/api/certificates/{certificate_id}/authenticity", "GET"),
        ("/api/certificates/{certificate_id}/authenticity/history", "GET"),
        ("/api/certificates/{certificate_id}/extract-text", "POST"),
        ("/api/certificates/{certificate_id}/extract-ai", "POST"),
    }
    certificate_id_routes = {
        (route_path, method.upper())
        for route_path, operations in app.openapi()["paths"].items()
        if route_path.startswith("/api/certificates/{certificate_id}")
        for method in operations
    }
    assert certificate_id_routes == expected_routes

    headers = {"Authorization": f"Bearer {token_b}"}
    for route_path, method in certificate_id_routes:
        payload = None
        if route_path.endswith("/rename"):
            payload = {"custom_display_name": "Unauthorized"}
        elif route_path.endswith("/review"):
            payload = {
                "person_name": "Alice",
                "certificate_title": "Owned",
                "verification_status": "verified",
            }
        elif route_path.endswith("/authenticity/verify"):
            payload = {}

        response = client.request(
            method,
            route_path.replace("{certificate_id}", str(certificate_id)),
            headers=headers,
            json=payload,
        )
        assert response.status_code in {403, 404}, (
            method,
            route_path,
            response.status_code,
        )


def test_delete_certificate_enforces_ownership_and_removes_file(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    """Deleting a certificate verifies ownership and removes both DB row and file on disk."""
    client, session_factory, upload_dir = cert_env
    token_a = _create_user_token(client, "Alice", "alice@example.com")
    token_b = _create_user_token(client, "Bob", "bob@example.com")

    upload_res = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[("files", ("alice_cert.pdf", VALID_PDF_BYTES, "application/pdf"))],
    )
    cert_id = upload_res.json()["certificates"][0]["id"]
    assert len(list(upload_dir.iterdir())) == 1

    # Bob cannot delete Alice's certificate
    forbidden_del = client.delete(
        f"/api/certificates/{cert_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert forbidden_del.status_code == 403
    assert len(list(upload_dir.iterdir())) == 1

    # Alice can delete her own certificate
    delete_res = client.delete(
        f"/api/certificates/{cert_id}",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert delete_res.status_code == 200
    assert list(upload_dir.iterdir()) == []

    with session_factory() as db:
        assert db.get(Certificate, cert_id) is None

    after_del = client.get(
        f"/api/certificates/{cert_id}",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert after_del.status_code == 404


def test_delete_reports_file_cleanup_failure(
    cert_env: tuple[TestClient, sessionmaker[Session], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, upload_dir = cert_env
    token = _create_user_token(client, "Alice", "cleanup-failure@example.com")
    uploaded = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", ("owned.pdf", VALID_PDF_BYTES, "application/pdf"))],
    )
    certificate_id = uploaded.json()["certificates"][0]["id"]
    stored_file = next(upload_dir.iterdir())

    def fail_unlink(_path: Path, *args, **kwargs) -> None:
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    response = client.delete(
        f"/api/certificates/{certificate_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 500
    assert "could not be removed" in response.json()["detail"]
    assert stored_file.exists()
    with session_factory() as db:
        assert db.get(Certificate, certificate_id) is None

