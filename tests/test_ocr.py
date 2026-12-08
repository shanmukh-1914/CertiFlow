"""Unit and endpoint tests for Phase 7 OCR and PDF certificate text extraction."""

from collections.abc import Generator
from pathlib import Path

import fitz
import pytesseract
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.services import ocr_service
from backend.services.ocr_service import (
    EmptyOrCorruptedFileError,
    OCRDependencyError,
    UnsupportedFileTypeError,
    extract_text_from_file,
)


def _create_digital_pdf(path: Path, pages: list[str]) -> Path:
    """Generate a real PDF with selectable text using PyMuPDF."""
    doc = fitz.open()
    for page_text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), page_text, fontsize=12)
    doc.save(path)
    doc.close()
    return path


def _create_scanned_pdf(path: Path, num_pages: int = 1) -> Path:
    """Generate a PDF containing only rasterized image content (no selectable text)."""
    doc = fitz.open()
    for _ in range(num_pages):
        img = Image.new("RGB", (400, 200), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([20, 20, 380, 180], outline=(73, 58, 45), width=3)
        img_path = path.with_suffix(".tmp_page.png")
        img.save(img_path)

        page = doc.new_page(width=400, height=200)
        page.insert_image(fitz.Rect(0, 0, 400, 200), filename=str(img_path))
        img_path.unlink(missing_ok=True)
    doc.save(path)
    doc.close()
    return path


def _create_sample_image(path: Path, fmt: str) -> Path:
    """Generate a valid sample image file using Pillow."""
    img = Image.new("RGB", (320, 140), color=(247, 244, 238))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 310, 130], outline=(233, 150, 77), width=4)
    img.save(path, format=fmt)
    return path


def test_extract_text_from_digital_pdf(tmp_path: Path) -> None:
    """PyMuPDF should extract selectable text directly without invoking OCR."""
    sample_text = (
        "Certificate of Completion\n"
        "Awarded to Ada Lovelace for Systems Engineering\n"
        "Issued by Analytical Computing Institute"
    )
    pdf_path = _create_digital_pdf(tmp_path / "digital_cert.pdf", [sample_text])

    ocr_called = False

    def fail_if_ocr_called(_image: Image.Image) -> str:
        nonlocal ocr_called
        ocr_called = True
        return "should not run"

    result = extract_text_from_file(pdf_path, ocr_fn=fail_if_ocr_called)

    assert ocr_called is False
    assert result.method == "pymupdf"
    assert result.page_count == 1
    assert "Ada Lovelace" in result.text
    assert "Analytical Computing Institute" in result.text
    assert result.character_count == len(result.text)


def test_extract_text_from_scanned_pdf_triggers_ocr_fallback(tmp_path: Path) -> None:
    """Scanned PDFs with insufficient selectable text should render pages and run OCR."""
    pdf_path = _create_scanned_pdf(tmp_path / "scanned_cert.pdf", num_pages=2)

    ocr_images_seen: list[tuple[int, int]] = []

    def mock_ocr(image: Image.Image) -> str:
        ocr_images_seen.append(image.size)
        return f"Scanned Page {len(ocr_images_seen)}: Certificate for Grace Hopper"

    result = extract_text_from_file(pdf_path, ocr_fn=mock_ocr)

    assert len(ocr_images_seen) == 2
    assert result.method == "pymupdf_ocr"
    assert result.page_count == 2
    assert "Scanned Page 1: Certificate for Grace Hopper" in result.text
    assert "Scanned Page 2: Certificate for Grace Hopper" in result.text


@pytest.mark.parametrize(
    ("filename", "fmt"),
    [
        ("cert_sample.jpg", "JPEG"),
        ("cert_sample.jpeg", "JPEG"),
        ("cert_sample.png", "PNG"),
    ],
)
def test_extract_text_from_image_formats(
    tmp_path: Path,
    filename: str,
    fmt: str,
) -> None:
    """JPG, JPEG, and PNG images should be loaded with Pillow and processed via OCR."""
    image_path = _create_sample_image(tmp_path / filename, fmt=fmt)

    def mock_ocr(image: Image.Image) -> str:
        assert image.mode == "L"
        return "  Certificate of Achievement\r\n\r\n\r\nAwarded to Alan Turing   "

    result = extract_text_from_file(image_path, ocr_fn=mock_ocr)

    assert result.method == "tesseract_ocr"
    assert result.page_count == 1
    assert result.text == "Certificate of Achievement\n\nAwarded to Alan Turing"
    assert result.character_count == len(result.text)


def test_error_handling_for_unsupported_empty_and_corrupted_files(tmp_path: Path) -> None:
    """Unsupported, missing, empty, and corrupted files should raise clear extraction errors."""
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("plain text", encoding="utf-8")
    with pytest.raises(UnsupportedFileTypeError):
        extract_text_from_file(txt_file)

    with pytest.raises(EmptyOrCorruptedFileError):
        extract_text_from_file(tmp_path / "does_not_exist.pdf")

    empty_pdf = tmp_path / "empty.pdf"
    empty_pdf.write_bytes(b"")
    with pytest.raises(EmptyOrCorruptedFileError):
        extract_text_from_file(empty_pdf)

    empty_png = tmp_path / "empty.png"
    empty_png.write_bytes(b"")
    with pytest.raises(EmptyOrCorruptedFileError):
        extract_text_from_file(empty_png)

    corrupt_pdf = tmp_path / "corrupt.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\nnot-valid-pdf-body")
    with pytest.raises(EmptyOrCorruptedFileError):
        extract_text_from_file(corrupt_pdf)

    corrupt_jpg = tmp_path / "corrupt.jpg"
    corrupt_jpg.write_bytes(b"\xff\xd8\xffcorrupt-image-bytes")
    with pytest.raises(EmptyOrCorruptedFileError):
        extract_text_from_file(corrupt_jpg)


def test_missing_tesseract_binary_raises_clear_dependency_error(tmp_path: Path) -> None:
    """Missing Tesseract binary should raise OCRDependencyError with setup guidance."""
    png_path = _create_sample_image(tmp_path / "sample.png", fmt="PNG")

    def raise_not_found(_image: Image.Image) -> str:
        raise pytesseract.TesseractNotFoundError()

    with pytest.raises(OCRDependencyError, match="Tesseract OCR"):
        extract_text_from_file(png_path, ocr_fn=raise_not_found)


@pytest.fixture()
def ocr_api_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, Path], None, None]:
    """Provide isolated DB, upload folder, and TestClient for extract-text endpoint tests."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-ocr-api-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    db_file = tmp_path / "test_ocr_api.db"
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
            yield client, tmp_path
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def _register_and_login(client: TestClient, email: str) -> str:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": "Ada Lovelace", "email": email, "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def test_extract_text_endpoint_auth_ownership_and_extraction(
    ocr_api_env: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/certificates/{id}/extract-text should enforce auth, ownership, and extract text."""
    client, tmp_dir = ocr_api_env
    token_a = _register_and_login(client, "alice@example.com")
    token_b = _register_and_login(client, "bob@example.com")

    pdf_path = _create_digital_pdf(
        tmp_dir / "sample_upload.pdf",
        ["Certificate of Excellence\nIssued to Alice for Cloud Architecture"],
    )
    png_path = _create_sample_image(tmp_dir / "sample_upload.png", fmt="PNG")

    up_pdf = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[("files", ("sample_upload.pdf", pdf_path.read_bytes(), "application/pdf"))],
    )
    assert up_pdf.status_code == 201
    pdf_cert_id = up_pdf.json()["certificates"][0]["id"]

    up_png = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token_a}"},
        files=[("files", ("sample_upload.png", png_path.read_bytes(), "image/png"))],
    )
    assert up_png.status_code == 201
    png_cert_id = up_png.json()["certificates"][0]["id"]

    # Unauthenticated access rejected
    assert client.post(f"/api/certificates/{pdf_cert_id}/extract-text").status_code == 401

    # Cross-user access rejected
    assert (
        client.post(
            f"/api/certificates/{pdf_cert_id}/extract-text",
            headers={"Authorization": f"Bearer {token_b}"},
        ).status_code
        == 403
    )

    # Owner digital PDF extraction succeeds
    pdf_res = client.post(
        f"/api/certificates/{pdf_cert_id}/extract-text",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert pdf_res.status_code == 200
    pdf_body = pdf_res.json()
    assert pdf_body["extraction_method"] == "pymupdf"
    assert "Cloud Architecture" in pdf_body["extracted_text"]

    # Owner PNG extraction succeeds with mocked pytesseract
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_string",
        lambda _img: "Certificate from Image OCR\nRecipient: Alice",
    )
    png_res = client.post(
        f"/api/certificates/{png_cert_id}/extract-text",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert png_res.status_code == 200
    png_body = png_res.json()
    assert png_body["extraction_method"] == "tesseract_ocr"
    assert "Certificate from Image OCR" in png_body["extracted_text"]

