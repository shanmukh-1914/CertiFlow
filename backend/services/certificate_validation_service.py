"""Certificate-only upload content validation service."""

import tempfile
from pathlib import Path

from fastapi import HTTPException, status

from backend.schemas import ExtractedCertificateFields
from backend.services.groq_service import (
    EmptyCertificateTextError,
    GroqAPIError,
    GroqAuthenticationError,
    GroqConfigurationError,
    GroqMalformedResponseError,
    GroqRateLimitError,
    validate_and_extract_certificate_with_groq,
)
from backend.services.ocr_service import (
    EmptyOrCorruptedFileError,
    OCRDependencyError,
    TextExtractionError,
    extract_text_from_file,
)

NON_CERTIFICATE_ERROR_MESSAGE = (
    "This file does not appear to be a certificate. Please upload a valid certificate."
)


def validate_certificate_content(
    content: bytes,
    extension: str,
) -> tuple[str, ExtractedCertificateFields]:
    """Run OCR and Groq AI classification+extraction on uploaded bytes before accepting."""
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=extension, delete=False) as tmp:
            tmp.write(content)
            temp_path = Path(tmp.name)

        try:
            extraction = extract_text_from_file(temp_path)
        except OCRDependencyError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="OCR service is temporarily unavailable. Please try again later.",
            ) from exc
        except (EmptyOrCorruptedFileError, TextExtractionError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unable to read document content for validation: {exc}",
            ) from exc

        extracted_text = (extraction.text or "").strip()
        if not extracted_text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=NON_CERTIFICATE_ERROR_MESSAGE,
            )

        try:
            result = validate_and_extract_certificate_with_groq(extracted_text)
        except EmptyCertificateTextError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=NON_CERTIFICATE_ERROR_MESSAGE,
            ) from exc
        except GroqRateLimitError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Certificate validation service is temporarily rate-limited. Please try again shortly.",
            ) from exc
        except GroqAPIError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Certificate validation service timed out or is temporarily unavailable. Please try again.",
            ) from exc
        except (GroqConfigurationError, GroqAuthenticationError, GroqMalformedResponseError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Certificate validation service is temporarily unavailable. Please try again.",
            ) from exc

        if not result.is_certificate:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=NON_CERTIFICATE_ERROR_MESSAGE,
            )

        return extracted_text, result.extracted_fields or ExtractedCertificateFields()
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
