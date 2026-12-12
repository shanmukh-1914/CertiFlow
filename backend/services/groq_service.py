"""Groq AI service for structured certificate metadata extraction."""

import json
import logging
import os
import re

from dotenv import load_dotenv
from groq import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AuthenticationError,
    Groq,
    RateLimitError,
)
from pydantic import ValidationError

from backend.schemas import (
    ALLOWED_CERTIFICATE_CATEGORIES,
    CertificateValidationAndExtractionResult,
    ExtractedCertificateFields,
)

load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"


class GroqServiceError(Exception):
    """Base exception for Groq AI extraction failures."""


class GroqConfigurationError(GroqServiceError):
    """Raised when GROQ_API_KEY or GROQ_MODEL is missing or invalid."""


class GroqAuthenticationError(GroqServiceError):
    """Raised when Groq rejects the configured API key."""


class GroqRateLimitError(GroqServiceError):
    """Raised when Groq rate limits are exceeded."""


class GroqAPIError(GroqServiceError):
    """Raised when Groq returns an API, connection, or timeout error."""


class GroqMalformedResponseError(GroqServiceError):
    """Raised when the AI response is not valid JSON or fails schema validation."""


class EmptyCertificateTextError(GroqServiceError):
    """Raised when extracted certificate text is empty or whitespace-only."""


def _get_groq_config() -> tuple[str, str]:
    """Read GROQ_API_KEY and GROQ_MODEL from environment variables."""
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key or api_key == "your_groq_api_key_here":
        raise GroqConfigurationError("Groq AI service is not configured.")

    model = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
    return api_key, model


def _testing_fake_extracted_fields() -> ExtractedCertificateFields:
    """Return fixed certificate fields for explicitly enabled local E2E runs."""
    return ExtractedCertificateFields(
        person_name="E2E Test User",
        certificate_title="Cyber Security Foundations",
        organizer="CertiFlow Testing Academy",
        start_date="2026-10-01",
        end_date="2026-10-02",
        duration="2 days",
        category="Professional Certification",
        additional_details={
            "credential_id": "E2E-AUTHENTIC-001",
            "skills": ["security", "cloud resilience"],
        },
    )


def _build_system_prompt() -> str:
    """Build deterministic system instructions for structured JSON extraction."""
    categories = ", ".join(ALLOWED_CERTIFICATE_CATEGORIES)
    return (
        "You are a precise certificate information extraction assistant. "
        "Extract structured metadata from the provided certificate text and return ONLY a JSON object "
        "with these keys: person_name, certificate_title, organizer, start_date, end_date, "
        "duration, category, additional_details.\n"
        "Rules:\n"
        "1. If a field is missing, ambiguous, or not explicitly present, return null for that field.\n"
        "2. Never invent, guess, or fabricate any certificate information.\n"
        "3. Format start_date and end_date as YYYY-MM-DD if present, otherwise null.\n"
        f"4. category MUST be one of: {categories} (or null if unclear).\n"
        "5. additional_details must be a JSON object (or null) containing ONLY extra certificate-specific "
        "fields explicitly supported by the text (such as company_name, internship_role, skills, "
        "credential_id, issue_date, expiry_date, event_date, award_date, description, grade, mode). "
        "Do not duplicate the 7 common fields inside additional_details.\n"
        "6. Return valid JSON only, with no markdown or extra commentary."
    )


def _strip_markdown_fences(raw_content: str) -> str:
    """Remove optional markdown code fences around a JSON response."""
    cleaned = raw_content.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def extract_certificate_fields_with_groq(
    extracted_text: str,
    client: Groq | None = None,
) -> ExtractedCertificateFields:
    """Send extracted certificate text to Groq and validate structured JSON output."""
    cleaned_text = (extracted_text or "").strip()
    if not cleaned_text:
        raise EmptyCertificateTextError("Certificate text is empty; nothing to extract.")

    from backend.services.testing_fakes import testing_fake_enabled

    if testing_fake_enabled("TESTING_FAKE_AI"):
        return _testing_fake_extracted_fields()

    if client is None:
        api_key, model = _get_groq_config()
        try:
            timeout_sec = float(os.getenv("GROQ_TIMEOUT_SECONDS", "20.0"))
        except ValueError:
            timeout_sec = 20.0
        timeout_sec = max(3.0, min(60.0, timeout_sec))
        groq_client = Groq(api_key=api_key, timeout=timeout_sec)
    else:
        model = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
        groq_client = client

    try:
        completion = groq_client.chat.completions.create(
            model=model,
            temperature=0.0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": _build_system_prompt()},
                {
                    "role": "user",
                    "content": f"Extract certificate fields from this text:\n\n{cleaned_text}",
                },
            ],
        )
    except AuthenticationError as exc:
        logger.error("Groq authentication failed.")
        raise GroqAuthenticationError("AI extraction service authentication failed.") from exc
    except RateLimitError as exc:
        logger.warning("Groq rate limit exceeded.")
        raise GroqRateLimitError("AI extraction rate limit exceeded. Please try again later.") from exc
    except (APIConnectionError, APITimeoutError, APIError) as exc:
        logger.error("Groq API error: %s", exc.__class__.__name__)
        raise GroqAPIError("AI extraction service is temporarily unavailable.") from exc

    try:
        raw_content = completion.choices[0].message.content or ""
    except (AttributeError, IndexError) as exc:
        raise GroqMalformedResponseError("AI service returned an empty response.") from exc

    json_text = _strip_markdown_fences(raw_content)
    if not json_text:
        raise GroqMalformedResponseError("AI service returned an empty JSON payload.")

    try:
        parsed_payload = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise GroqMalformedResponseError("AI service returned malformed JSON.") from exc

    if not isinstance(parsed_payload, dict):
        raise GroqMalformedResponseError("AI service response must be a JSON object.")

    try:
        return ExtractedCertificateFields.model_validate(parsed_payload)
    except ValidationError as exc:
        raise GroqMalformedResponseError("AI response failed schema validation.") from exc


def _build_validation_and_extraction_prompt() -> str:
    """Build system instructions for combined certificate classification and extraction."""
    categories = ", ".join(ALLOWED_CERTIFICATE_CATEGORIES)
    return (
        "You are a strict certificate verification and metadata extraction assistant. "
        "Analyze the provided OCR/extracted text from an uploaded document and determine whether "
        "the document is GENUINELY a certificate.\n\n"
        "Genuine certificates include: participation, achievement, appreciation, course completion, "
        "training, workshop, internship, seminar/conference, professional, academic, or other legitimate certificates.\n"
        "Non-certificates that MUST be rejected (is_certificate: false): normal photographs, selfies/portraits, "
        "unrelated screenshots, bills/invoices/receipts, ID cards/identity documents, notes/assignments/textbooks, "
        "random images, and non-certificate PDFs/documents.\n\n"
        "Classification rules:\n"
        "1. Look for certificate-related evidence such as certificate wording, recipient/awardee, "
        "achievement or participation, issuing organization, program/course/event, completion or award statement, "
        "date, certificate number, and issuer/signatory.\n"
        "2. Do NOT accept a file merely because it contains the word 'certificate' (e.g. an invoice for a gift certificate, "
        "a textbook mentioning certificates, or a screenshot of a webpage).\n"
        "3. Do NOT require every field to exist; some genuine certificates omit dates, certificate numbers, or signatures.\n"
        "4. Do NOT reject genuine certificates because of different designs, languages, or layouts.\n"
        "5. Do NOT use filename or external assumptions.\n\n"
        "Return ONLY a JSON object with these keys:\n"
        "- is_certificate: boolean\n"
        "- confidence: number between 0.0 and 1.0\n"
        "- reason: brief string explaining the classification decision\n"
        "- extracted_fields: null if is_certificate is false; otherwise an object with keys: "
        "person_name, certificate_title, organizer, start_date, end_date, duration, category, additional_details.\n\n"
        "Extraction rules (when is_certificate is true):\n"
        "1. If a field is missing, ambiguous, or not explicitly present, return null for that field.\n"
        "2. Never invent, guess, or fabricate any certificate information.\n"
        "3. Format start_date and end_date as YYYY-MM-DD if present, otherwise null.\n"
        f"4. category MUST be one of: {categories} (or null if unclear).\n"
        "5. additional_details must be a JSON object (or null) containing ONLY extra certificate-specific "
        "fields explicitly supported by the text (such as company_name, internship_role, skills, "
        "credential_id, issue_date, expiry_date, event_date, award_date, description, grade, mode). "
        "Do not duplicate the 7 common fields inside additional_details.\n"
        "6. Return valid JSON only, with no markdown or extra commentary."
    )


def validate_and_extract_certificate_with_groq(
    extracted_text: str,
    client: Groq | None = None,
) -> CertificateValidationAndExtractionResult:
    """Classify whether text is a genuine certificate and extract fields in a single Groq call."""
    cleaned_text = (extracted_text or "").strip()
    if not cleaned_text:
        raise EmptyCertificateTextError("Certificate text is empty; nothing to validate.")

    from backend.services.testing_fakes import testing_fake_enabled

    if testing_fake_enabled("TESTING_FAKE_AI"):
        return CertificateValidationAndExtractionResult(
            is_certificate=True,
            confidence=1.0,
            reason="Deterministic local E2E certificate fixture.",
            extracted_fields=_testing_fake_extracted_fields(),
        )

    if client is None:
        api_key, model = _get_groq_config()
        try:
            timeout_sec = float(os.getenv("GROQ_TIMEOUT_SECONDS", "20.0"))
        except ValueError:
            timeout_sec = 20.0
        timeout_sec = max(3.0, min(60.0, timeout_sec))
        groq_client = Groq(api_key=api_key, timeout=timeout_sec)
    else:
        model = os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
        groq_client = client

    try:
        completion = groq_client.chat.completions.create(
            model=model,
            temperature=0.0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": _build_validation_and_extraction_prompt()},
                {
                    "role": "user",
                    "content": f"Validate and extract certificate fields from this text:\n\n{cleaned_text}",
                },
            ],
        )
    except AuthenticationError as exc:
        logger.error("Groq authentication failed.")
        raise GroqAuthenticationError("AI validation service authentication failed.") from exc
    except RateLimitError as exc:
        logger.warning("Groq rate limit exceeded.")
        raise GroqRateLimitError("AI validation rate limit exceeded. Please try again later.") from exc
    except (APIConnectionError, APITimeoutError, APIError) as exc:
        logger.error("Groq API error: %s", exc.__class__.__name__)
        raise GroqAPIError("AI validation service is temporarily unavailable.") from exc

    try:
        raw_content = completion.choices[0].message.content or ""
    except (AttributeError, IndexError) as exc:
        raise GroqMalformedResponseError("AI service returned an empty response.") from exc

    json_text = _strip_markdown_fences(raw_content)
    if not json_text:
        raise GroqMalformedResponseError("AI service returned an empty JSON payload.")

    try:
        parsed_payload = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise GroqMalformedResponseError("AI service returned malformed JSON.") from exc

    if not isinstance(parsed_payload, dict):
        raise GroqMalformedResponseError("AI service response must be a JSON object.")

    try:
        return CertificateValidationAndExtractionResult.model_validate(parsed_payload)
    except ValidationError as exc:
        raise GroqMalformedResponseError("AI response failed schema validation.") from exc

