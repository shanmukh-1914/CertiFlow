"""Certificate text extraction service using PyMuPDF and Tesseract OCR."""

import io
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import fitz
import pytesseract
from dotenv import load_dotenv
from PIL import Image, ImageOps, UnidentifiedImageError

load_dotenv()

SUPPORTED_PDF_EXTENSIONS = {".pdf"}
SUPPORTED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
SUPPORTED_EXTENSIONS = SUPPORTED_PDF_EXTENSIONS | SUPPORTED_IMAGE_EXTENSIONS

MIN_PAGE_TEXT_CHARS = 30
OCR_RENDER_DPI = 200


class TextExtractionError(Exception):
    """Base error raised when certificate text extraction fails."""


class UnsupportedFileTypeError(TextExtractionError):
    """Raised when a file does not have a supported certificate extension."""


class EmptyOrCorruptedFileError(TextExtractionError):
    """Raised when a file is missing, empty, unreadable, or corrupted."""


class OCRDependencyError(TextExtractionError):
    """Raised when the Tesseract OCR executable is missing or misconfigured."""


@dataclass(frozen=True)
class ExtractionResult:
    """Structured result returned by certificate text extraction."""

    text: str
    method: str
    page_count: int
    character_count: int


def _configure_tesseract_cmd() -> None:
    """Point pytesseract to TESSERACT_CMD if configured in environment variables."""
    tesseract_cmd = os.getenv("TESSERACT_CMD", "").strip()
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd


def _clean_extracted_text(raw_text: str) -> str:
    """Normalize line endings and collapse excessive blank lines."""
    normalized_lines = [line.rstrip() for line in raw_text.replace("\r\n", "\n").splitlines()]
    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(normalized_lines))
    return collapsed.strip()


def _non_whitespace_length(text: str) -> int:
    """Count non-whitespace characters to judge whether a PDF page has real text."""
    return len("".join(text.split()))


def _run_ocr_on_image(
    image: Image.Image,
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> str:
    """Run Tesseract OCR on a Pillow Image with friendly dependency error handling."""
    _configure_tesseract_cmd()
    prepared = ImageOps.exif_transpose(image).convert("L")
    runner = ocr_fn or pytesseract.image_to_string

    try:
        return runner(prepared) or ""
    except pytesseract.TesseractNotFoundError as exc:
        raise OCRDependencyError(
            "Tesseract OCR executable was not found. Install Tesseract OCR or set "
            "TESSERACT_CMD in your .env file."
        ) from exc
    except pytesseract.TesseractError as exc:
        raise TextExtractionError(f"Tesseract OCR failed to process the image: {exc}") from exc


def extract_text_from_image(
    file_path: str | Path,
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> ExtractionResult:
    """Extract text from a JPG, JPEG, or PNG image using Pillow and Tesseract OCR."""
    path = Path(file_path)
    if not path.is_file():
        raise EmptyOrCorruptedFileError(f"Certificate file not found: {path.name}")
    if path.stat().st_size == 0:
        raise EmptyOrCorruptedFileError(f"Certificate image '{path.name}' is empty.")

    try:
        with Image.open(path) as verification_img:
            verification_img.verify()
        with Image.open(path) as img:
            img.load()
            raw_text = _run_ocr_on_image(img, ocr_fn=ocr_fn)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise EmptyOrCorruptedFileError(
            f"Certificate image '{path.name}' is corrupted or unreadable."
        ) from exc

    cleaned_text = _clean_extracted_text(raw_text)
    return ExtractionResult(
        text=cleaned_text,
        method="tesseract_ocr",
        page_count=1,
        character_count=len(cleaned_text),
    )


def extract_text_from_pdf(
    file_path: str | Path,
    min_page_chars: int = MIN_PAGE_TEXT_CHARS,
    dpi: int = OCR_RENDER_DPI,
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> ExtractionResult:
    """Extract text from a PDF with PyMuPDF, falling back to page OCR for scanned pages."""
    path = Path(file_path)
    if not path.is_file():
        raise EmptyOrCorruptedFileError(f"Certificate file not found: {path.name}")
    if path.stat().st_size == 0:
        raise EmptyOrCorruptedFileError(f"Certificate PDF '{path.name}' is empty.")

    try:
        doc = fitz.open(path)
    except (fitz.FileDataError, RuntimeError, ValueError, OSError) as exc:
        raise EmptyOrCorruptedFileError(
            f"Certificate PDF '{path.name}' is corrupted or unreadable."
        ) from exc

    try:
        if doc.is_encrypted and not doc.authenticate(""):
            raise EmptyOrCorruptedFileError(
                f"Certificate PDF '{path.name}' is password-protected and cannot be read."
            )
        if doc.page_count == 0:
            raise EmptyOrCorruptedFileError(f"Certificate PDF '{path.name}' contains no pages.")

        page_texts: list[str] = []
        used_ocr = False
        render_matrix = fitz.Matrix(dpi / 72.0, dpi / 72.0)

        for page in doc:
            direct_text = page.get_text("text") or ""
            if _non_whitespace_length(direct_text) >= min_page_chars:
                page_texts.append(direct_text)
                continue

            pixmap = page.get_pixmap(matrix=render_matrix, alpha=False)
            png_bytes = pixmap.tobytes("png")
            with Image.open(io.BytesIO(png_bytes)) as rendered_image:
                rendered_image.load()
                ocr_text = _run_ocr_on_image(rendered_image, ocr_fn=ocr_fn)

            used_ocr = True
            # Prefer OCR text for scanned pages; keep direct text if OCR returned nothing.
            page_texts.append(ocr_text if _non_whitespace_length(ocr_text) > 0 else direct_text)

        page_count = doc.page_count
    except TextExtractionError:
        raise
    except (fitz.FileDataError, RuntimeError, ValueError, OSError) as exc:
        raise EmptyOrCorruptedFileError(
            f"Certificate PDF '{path.name}' could not be parsed cleanly."
        ) from exc
    finally:
        doc.close()

    cleaned_text = _clean_extracted_text("\n\n".join(page_texts))
    method = "pymupdf_ocr" if used_ocr else "pymupdf"
    return ExtractionResult(
        text=cleaned_text,
        method=method,
        page_count=page_count,
        character_count=len(cleaned_text),
    )


def extract_text_from_file(
    file_path: str | Path,
    min_page_chars: int = MIN_PAGE_TEXT_CHARS,
    dpi: int = OCR_RENDER_DPI,
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> ExtractionResult:
    """Extract text from a supported PDF or image certificate file."""
    path = Path(file_path)
    extension = path.suffix.lower()

    if extension not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFileTypeError(
            f"Unsupported file extension '{extension or '(none)'}'. "
            "Supported formats: PDF, JPG, JPEG, and PNG."
        )

    if extension in SUPPORTED_PDF_EXTENSIONS:
        return extract_text_from_pdf(
            path,
            min_page_chars=min_page_chars,
            dpi=dpi,
            ocr_fn=ocr_fn,
        )

    return extract_text_from_image(path, ocr_fn=ocr_fn)

