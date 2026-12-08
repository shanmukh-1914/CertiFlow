"""Tests for authenticated certificate file preview and thumbnail endpoints."""

import io
from collections.abc import Generator
from pathlib import Path

import fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app


def _make_pdf_bytes() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Verified Certificate Preview Test", fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def _make_image_bytes(fmt: str) -> bytes:
    img = Image.new("RGB", (120, 80), color=(233, 150, 77))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.fixture()
def preview_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, Path], None, None]:
    """Provide isolated SQLite DB, upload dir, and TestClient."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-preview-32b")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    db_file = tmp_path / "test_preview.db"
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
            yield client, upload_dir
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def _create_user_token(client: TestClient, email: str) -> str:
    client.post(
        "/api/auth/register",
        json={"full_name": "Ada", "email": email, "password": "StrongPassword1!"},
    )
    return client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    ).json()["access_token"]


def test_pdf_jpg_png_file_and_thumbnail_previews_and_security(
    preview_env: tuple[TestClient, Path],
) -> None:
    """Owner can fetch PDF/JPG/PNG files and thumbnails; unauthenticated/other users are blocked."""
    client, upload_dir = preview_env
    token_a = _create_user_token(client, "alice@example.com")
    token_b = _create_user_token(client, "bob@example.com")
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    up = client.post(
        "/api/certificates/upload",
        headers=headers_a,
        files=[
            ("files", ("doc.pdf", _make_pdf_bytes(), "application/pdf")),
            ("files", ("photo.jpg", _make_image_bytes("JPEG"), "image/jpeg")),
            ("files", ("badge.png", _make_image_bytes("PNG"), "image/png")),
        ],
    )
    assert up.status_code == 201
    certs = up.json()["certificates"]
    pdf_id, jpg_id, png_id = certs[0]["id"], certs[1]["id"], certs[2]["id"]

    # Unauthenticated -> 401
    assert client.get(f"/api/certificates/{pdf_id}/file").status_code == 401
    assert client.get(f"/api/certificates/{pdf_id}/thumbnail").status_code == 401

    # Cross-user -> 403
    assert client.get(f"/api/certificates/{pdf_id}/file", headers=headers_b).status_code == 403
    assert client.get(f"/api/certificates/{pdf_id}/thumbnail", headers=headers_b).status_code == 403

    # Owner PDF file & PNG thumbnail
    pdf_file = client.get(f"/api/certificates/{pdf_id}/file", headers=headers_a)
    assert pdf_file.status_code == 200
    assert pdf_file.headers["content-type"] == "application/pdf"
    assert pdf_file.content.startswith(b"%PDF-")

    pdf_thumb = client.get(f"/api/certificates/{pdf_id}/thumbnail", headers=headers_a)
    assert pdf_thumb.status_code == 200
    assert pdf_thumb.headers["content-type"] == "image/png"
    assert pdf_thumb.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Owner JPG & PNG
    jpg_file = client.get(f"/api/certificates/{jpg_id}/file", headers=headers_a)
    assert jpg_file.status_code == 200
    assert jpg_file.headers["content-type"] == "image/jpeg"

    png_thumb = client.get(f"/api/certificates/{png_id}/thumbnail", headers=headers_a)
    assert png_thumb.status_code == 200
    assert png_thumb.headers["content-type"] == "image/png"

    # Missing file on disk -> 404 without leaking path
    for p in upload_dir.iterdir():
        p.unlink()
    missing_res = client.get(f"/api/certificates/{pdf_id}/file", headers=headers_a)
    assert missing_res.status_code == 404
    assert str(upload_dir) not in missing_res.text

