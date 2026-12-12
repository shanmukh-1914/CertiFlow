"""Pydantic request and response schemas for authentication."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

ALLOWED_CERTIFICATE_CATEGORIES = (
    "FDP",
    "Workshop",
    "Internship",
    "Webinar",
    "Conference",
    "Training",
    "Academic",
    "Professional Certification",
    "Achievement",
    "Participation",
    "Other",
)

CertificateCategory = Literal[
    "FDP",
    "Workshop",
    "Internship",
    "Webinar",
    "Conference",
    "Training",
    "Academic",
    "Professional Certification",
    "Achievement",
    "Participation",
    "Other",
]

AuthenticityVerdict = Literal[
    "authentic",
    "mismatch",
    "likely_fake",
    "suspicious",
    "unverifiable",
    "error",
]

_COMMON_CERTIFICATE_KEYS = {
    "person_name",
    "certificate_title",
    "organizer",
    "start_date",
    "end_date",
    "duration",
    "category",
}


def normalize_additional_details(raw: object) -> dict[str, Any] | None:
    """Clean certificate-specific details, dropping empty values and duplicate common fields."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("additional_details must be a JSON object.")

    cleaned: dict[str, Any] = {}
    for raw_key, raw_val in raw.items():
        key = str(raw_key).strip()
        if not key or key.lower() in _COMMON_CERTIFICATE_KEYS:
            continue
        if raw_val is None:
            continue
        if isinstance(raw_val, list):
            items = [str(item).strip() for item in raw_val if str(item).strip()]
            if items:
                cleaned[key] = ", ".join(items)
            continue
        val_str = str(raw_val).strip()
        if not val_str or val_str.lower() in {"null", "none", "n/a", "unknown", "not available"}:
            continue
        cleaned[key] = val_str

    return cleaned or None


def validate_password_strength(password: str) -> str:
    """Enforce strong password composition rules."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise ValueError("Password must be 128 characters or less.")
    if not any(ch.isupper() for ch in password):
        raise ValueError("Password must contain at least one uppercase letter.")
    if not any(ch.islower() for ch in password):
        raise ValueError("Password must contain at least one lowercase letter.")
    if not any(ch.isdigit() for ch in password):
        raise ValueError("Password must contain at least one number.")
    if not any(not ch.isalnum() for ch in password):
        raise ValueError("Password must contain at least one special character.")
    return password


class UserRegisterRequest(BaseModel):
    """Payload for registering a new CertiFlow user."""

    full_name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="User's full display name.",
        examples=["Ada Lovelace"],
    )
    email: EmailStr = Field(
        ...,
        description="Unique email address used for login.",
        examples=["ada@example.com"],
    )
    password: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="Plain-text password (hashed before storage; never persisted directly).",
    )

    @field_validator("password")
    @classmethod
    def check_password_strength(cls, value: str) -> str:
        """Enforce the same password composition policy used by reset and change flows."""
        return validate_password_strength(value)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        """Strip whitespace and ensure full_name is not blank."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Full name must not be blank.")
        return cleaned


class UserLoginRequest(BaseModel):
    """Payload for authenticating an existing user."""

    email: EmailStr = Field(
        ...,
        description="Registered email address.",
        examples=["ada@example.com"],
    )
    password: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="User password.",
    )


class UserResponse(BaseModel):
    """Public user representation excluding sensitive credential fields."""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="Unique user ID.")
    full_name: str = Field(..., description="User's full name.")
    email: EmailStr = Field(..., description="User's email address.")
    created_at: datetime = Field(..., description="UTC timestamp when the account was created.")


class ProfileVisibilityRequest(BaseModel):
    """Payload for changing whether a public profile can be viewed."""

    profile_public: bool


class PublicProfileSettingsResponse(BaseModel):
    """Authenticated user's public-profile settings and certificate counts."""

    profile_url: str
    public_slug: str
    profile_public: bool
    authentic_count: int
    self_declared_count: int


class PublicCertificateResponse(BaseModel):
    """Safe certificate details intentionally exposed on a public profile."""

    title: str
    organizer: str | None = None
    category: str | None = None
    issue_date: date | None = None
    verdict: str
    checked_at: datetime | None = None
    verification_url: str | None = None
    public_id: str
    issuer: str | None = None


class PublicProfileResponse(BaseModel):
    """Public profile payload without private account or database identifiers."""

    full_name: str
    member_since: datetime
    issuer_verified: list[PublicCertificateResponse]
    self_declared: list[PublicCertificateResponse]


class TokenResponse(BaseModel):
    """JWT access token payload returned after successful login."""

    access_token: str = Field(..., description="Signed JWT bearer access token.")
    token_type: str = Field(default="bearer", description="Authentication scheme.")
    expires_in: int = Field(..., description="Token lifetime in seconds.")
    user: UserResponse = Field(..., description="Authenticated user profile.")


class ForgotPasswordRequest(BaseModel):
    """Payload to request a 6-digit password reset OTP via email."""

    email: EmailStr = Field(
        ...,
        description="Registered email address.",
        examples=["ada@example.com"],
    )


class ForgotPasswordResponse(BaseModel):
    """Generic response returned after requesting a password reset OTP."""

    message: str = Field(..., description="Non-enumerating status message.")
    cooldown_seconds: int = Field(..., description="Seconds before another OTP can be requested.")


class VerifyResetOTPRequest(BaseModel):
    """Payload to verify a 6-digit password reset OTP."""

    email: EmailStr = Field(..., description="Registered email address.")
    otp: str = Field(..., description="6-digit numeric verification code.")

    @field_validator("otp")
    @classmethod
    def validate_otp_format(cls, value: str) -> str:
        """Ensure OTP consists of exactly 6 numeric digits."""
        cleaned = value.strip()
        if len(cleaned) != 6 or not cleaned.isdigit():
            raise ValueError("OTP must be a 6-digit numeric code.")
        return cleaned


class VerifyResetOTPResponse(BaseModel):
    """Response returned after successful OTP verification."""

    message: str = Field(..., description="Verification confirmation message.")
    reset_token: str = Field(..., description="Single-use token required to complete password reset.")
    expires_in_seconds: int = Field(..., description="Seconds remaining before reset token expires.")


class ResetPasswordRequest(BaseModel):
    """Payload to set a new password using a verified reset token."""

    email: EmailStr = Field(..., description="Registered email address.")
    reset_token: str = Field(..., min_length=16, description="Verified reset token.")
    new_password: str = Field(
        ...,
        min_length=8,
        max_length=128,
        description="New strong password.",
    )
    confirm_password: str | None = Field(
        default=None,
        description="Optional confirmation password matching new_password.",
    )

    @field_validator("new_password")
    @classmethod
    def check_password_strength(cls, value: str) -> str:
        """Validate new password strength requirements."""
        return validate_password_strength(value)

    @model_validator(mode="after")
    def check_passwords_match(self) -> "ResetPasswordRequest":
        """Ensure confirm_password matches new_password when provided."""
        if self.confirm_password is not None and self.new_password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class ChangePasswordRequest(BaseModel):
    """Payload for an authenticated user changing their own password."""

    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str | None = Field(default=None)

    @field_validator("new_password")
    @classmethod
    def check_new_password_strength(cls, value: str) -> str:
        """Validate new password strength requirements."""
        return validate_password_strength(value)

    @model_validator(mode="after")
    def check_passwords_match(self) -> "ChangePasswordRequest":
        """Ensure confirm_password matches new_password when provided."""
        if self.confirm_password is not None and self.new_password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class MessageResponse(BaseModel):
    """Simple confirmation message response."""

    message: str = Field(..., description="Operation status message.")


class CertificateResponse(BaseModel):
    """Public representation of an uploaded certificate record."""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., description="Unique certificate ID.")
    user_id: int = Field(..., description="Owner user ID.")
    filename: str = Field(..., description="Sanitized original filename.")
    person_name: str = Field(..., description="Certificate holder name.")
    certificate_title: str = Field(..., description="Certificate title or filename.")
    custom_display_name: str | None = Field(default=None, description="Optional user-defined display name.")
    organizer: str | None = Field(default=None, description="Issuing organization or institution.")
    start_date: date | None = Field(default=None, description="Start date.")
    end_date: date | None = Field(default=None, description="End date.")
    duration: str | None = Field(default=None, description="Program or course duration.")
    category: str | None = Field(default=None, description="Certificate category.")
    additional_details: dict[str, Any] | None = Field(
        default=None,
        description="Certificate-specific extracted details.",
    )
    credential_id: str | None = Field(default=None, description="Issuer credential identifier.")
    verification_url: str | None = Field(default=None, description="Official issuer verification URL.")
    authenticity_verdict: str | None = Field(
        default="not_checked",
        description="Latest issuer-backed authenticity result, separate from user review status.",
    )
    verification_status: str = Field(..., description="Current verification state.")
    extraction_status: str = Field(default="queued", description="Background extraction state.")
    extraction_error: str | None = Field(default=None, description="Last extraction error, if any.")
    created_at: datetime = Field(..., description="UTC timestamp when uploaded.")


class AuthenticitySignal(BaseModel):
    """Human-readable signal collected during an authenticity check."""

    code: str = Field(..., description="Stable identifier for the signal.")
    severity: Literal["info", "warning", "critical"] = Field(
        ...,
        description="Signal severity.",
    )
    message: str = Field(..., description="Explanation of the signal.")


class FieldComparison(BaseModel):
    """Comparison between a certificate field and the corresponding issuer value."""

    certificate_value: Any | None = Field(default=None, description="Value on the certificate.")
    issuer_value: Any | None = Field(default=None, description="Value in the issuer record.")
    match_level: str = Field(..., description="Exact, normalized, partial, missing, or mismatch.")
    score: float = Field(..., ge=0.0, le=1.0, description="Deterministic field comparison score.")


class CertificateAuthenticityResponse(BaseModel):
    """Persisted authenticity check and its supporting evidence."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    certificate_id: int
    verdict: AuthenticityVerdict
    confidence: float = Field(..., ge=0.0, le=1.0)
    method: Literal["issuer_page", "issuer_api", "pdf_signature", "forensics_only", "none"]
    issuer_key: str | None = None
    credential_id: str | None = None
    verification_url: str | None = None
    issuer_record: dict[str, Any] | None = None
    field_comparison: dict[str, FieldComparison] | None = None
    debug_details: dict[str, Any] | None = None
    signals: list[AuthenticitySignal] | None = None
    summary: str
    status: Literal["queued", "running", "completed", "failed"]
    error: str | None = None
    checked_at: datetime


class AuthenticityIssuerResponse(BaseModel):
    """Public issuer adapter information shown in verification help text."""

    key: str
    display_name: str
    example_url: str | None = None


class AuthenticityVerifyRequest(BaseModel):
    """Optional issuer credential values supplied or overridden by the user."""

    credential_id: str | None = Field(default=None, max_length=255)
    verification_url: HttpUrl | None = Field(default=None, max_length=1000)

    @field_validator("credential_id")
    @classmethod
    def strip_credential_id(cls, value: str | None) -> str | None:
        """Strip surrounding whitespace and treat an empty identifier as omitted."""
        if value is None:
            return None
        return value.strip() or None


class RejectedUploadItem(BaseModel):
    """Details about an uploaded file that was rejected during validation."""

    filename: str = Field(..., description="Original filename.")
    reason: str = Field(..., description="Reason the file was rejected.")


class CertificateUploadResponse(BaseModel):
    """Response returned after uploading one or more certificate files."""

    message: str = Field(..., description="Upload status summary.")
    uploaded_count: int = Field(..., description="Number of uploaded certificate files.")
    certificates: list[CertificateResponse] = Field(
        ...,
        description="Created certificate metadata records.",
    )
    rejected_files: list[RejectedUploadItem] = Field(
        default_factory=list,
        description="Files rejected during certificate-content validation.",
    )


class CertificateTextExtractionResponse(BaseModel):
    """Response returned after extracting raw text from an uploaded certificate."""

    certificate_id: int = Field(..., description="Certificate ID.")
    filename: str = Field(..., description="Certificate filename.")
    extraction_method: str = Field(
        ...,
        description="Method used (pymupdf, pymupdf_ocr, or tesseract_ocr).",
    )
    page_count: int = Field(..., description="Number of processed pages.")
    character_count: int = Field(..., description="Length of extracted text.")
    extracted_text: str = Field(..., description="Cleaned extracted certificate text.")


class ExtractedCertificateFields(BaseModel):
    """Structured certificate metadata extracted by Groq AI."""

    person_name: str | None = Field(default=None, description="Recipient full name.")
    certificate_title: str | None = Field(default=None, description="Title of the certificate.")
    organizer: str | None = Field(default=None, description="Issuing organization or institution.")
    start_date: date | None = Field(default=None, description="Start date in YYYY-MM-DD format.")
    end_date: date | None = Field(default=None, description="End date in YYYY-MM-DD format.")
    duration: str | None = Field(default=None, description="Program or course duration.")
    category: CertificateCategory | None = Field(
        default=None,
        description="Normalized certificate category.",
    )
    additional_details: dict[str, Any] | None = Field(
        default=None,
        description="Certificate-specific extracted fields.",
    )

    @field_validator("additional_details", mode="before")
    @classmethod
    def clean_additional_details(cls, value: object) -> dict[str, Any] | None:
        """Normalize certificate-specific details."""
        return normalize_additional_details(value)

    @field_validator("person_name", "certificate_title", "organizer", "duration", mode="before")
    @classmethod
    def normalize_optional_strings(cls, value: object) -> str | None:
        """Convert blank or placeholder strings to None."""
        if value is None:
            return None
        cleaned = str(value).strip()
        if not cleaned or cleaned.lower() in {"null", "none", "n/a", "unknown"}:
            return None
        return cleaned

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def normalize_optional_dates(cls, value: object) -> object:
        """Convert blank or placeholder date strings to None before date parsing."""
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned or cleaned.lower() in {"null", "none", "n/a", "unknown"}:
                return None
            return cleaned
        return value

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, value: object) -> str | None:
        """Match category case-insensitively against allowed categories."""
        if value is None:
            return None
        cleaned = str(value).strip()
        if not cleaned or cleaned.lower() in {"null", "none", "n/a", "unknown"}:
            return None
        lookup = {item.lower(): item for item in ALLOWED_CERTIFICATE_CATEGORIES}
        synonyms = {
            "course": "Training",
            "course completion": "Training",
            "online course": "Training",
            "seminar": "Conference",
            "certification": "Professional Certification",
            "appreciation": "Achievement",
        }
        lowered = cleaned.lower()
        matched = lookup.get(lowered) or synonyms.get(lowered)
        if matched is None:
            raise ValueError(
                f"Invalid category '{cleaned}'. Allowed: {', '.join(ALLOWED_CERTIFICATE_CATEGORIES)}"
            )
        return matched


class CertificateAIExtractionResponse(BaseModel):
    """Response returned after AI extraction; certificate remains pending user review."""

    certificate_id: int = Field(..., description="Certificate ID.")
    filename: str = Field(..., description="Certificate filename.")
    verification_status: str = Field(..., description="Remains pending until user reviews.")
    extraction_method: str = Field(..., description="OCR/PDF text extraction method used.")
    extracted_data: ExtractedCertificateFields = Field(
        ...,
        description="Structured fields extracted by Groq AI.",
    )


class CertificateReviewRequest(BaseModel):
    """Payload for user review and explicit approval/rejection of a certificate."""

    person_name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Reviewed recipient full name.",
    )
    certificate_title: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Reviewed certificate title.",
    )
    organizer: str | None = Field(default=None, max_length=255, description="Issuing organizer.")
    start_date: date | None = Field(default=None, description="Start date in YYYY-MM-DD format.")
    end_date: date | None = Field(default=None, description="End date in YYYY-MM-DD format.")
    duration: str | None = Field(default=None, max_length=100, description="Duration.")
    category: CertificateCategory | None = Field(default=None, description="Certificate category.")
    additional_details: dict[str, Any] | None = Field(
        default=None,
        description="User-reviewed certificate-specific details.",
    )
    verification_status: Literal["verified", "rejected"] = Field(
        ...,
        description="Explicit review decision: verified or rejected.",
    )

    @field_validator("additional_details", mode="before")
    @classmethod
    def clean_review_additional_details(cls, value: object) -> dict[str, Any] | None:
        """Normalize reviewed certificate-specific details."""
        return normalize_additional_details(value)

    @field_validator("person_name", "certificate_title")
    @classmethod
    def validate_required_text(cls, value: str) -> str:
        """Strip whitespace and reject blank required fields."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @field_validator("organizer", "duration", mode="before")
    @classmethod
    def normalize_optional_strings(cls, value: object) -> str | None:
        """Convert empty or whitespace-only optional strings to None."""
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def normalize_optional_dates(cls, value: object) -> object:
        """Convert empty date strings to None before date parsing."""
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, value: object) -> str | None:
        """Normalize empty category to None and match allowed categories case-insensitively."""
        if value is None:
            return None
        cleaned = str(value).strip()
        if not cleaned:
            return None
        lookup = {item.lower(): item for item in ALLOWED_CERTIFICATE_CATEGORIES}
        synonyms = {
            "course": "Training",
            "course completion": "Training",
            "online course": "Training",
            "seminar": "Conference",
            "certification": "Professional Certification",
            "appreciation": "Achievement",
        }
        lowered = cleaned.lower()
        matched = lookup.get(lowered) or synonyms.get(lowered)
        if matched is None:
            raise ValueError(
                f"Invalid category '{cleaned}'. Allowed: {', '.join(ALLOWED_CERTIFICATE_CATEGORIES)}"
            )
        return matched

    @field_validator("verification_status", mode="before")
    @classmethod
    def normalize_verification_status(cls, value: object) -> str:
        """Allow only 'verified' or 'rejected' (case-insensitive)."""
        cleaned = str(value).strip().lower()
        if cleaned not in {"verified", "rejected"}:
            raise ValueError("verification_status must be either 'verified' or 'rejected'.")
        return cleaned

    @model_validator(mode="after")
    def validate_date_order(self) -> "CertificateReviewRequest":
        """Ensure end_date is not earlier than start_date when both are provided."""
        if self.start_date is not None and self.end_date is not None:
            if self.end_date < self.start_date:
                raise ValueError("end_date cannot be earlier than start_date.")
        return self


class SemanticSearchRequest(BaseModel):
    """Payload for natural-language semantic search over verified certificates."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Natural-language search query.",
    )
    limit: int = Field(
        default=10,
        ge=1,
        le=20,
        description="Maximum number of results to return (1-20).",
    )

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        """Strip whitespace and reject blank search queries."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Search query must not be blank.")
        return cleaned


class SemanticSearchResult(BaseModel):
    """Ranked semantic search match hydrated from SQLite."""

    certificate_id: int
    certificate_title: str
    custom_display_name: str | None = None
    person_name: str
    organizer: str | None = None
    category: str | None = None
    duration: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    verification_status: str
    similarity_score: float
    ranking_score: float = 0.0


class CertificateRenameRequest(BaseModel):
    """Payload for updating a certificate's custom display name."""

    custom_display_name: str = Field(
        ...,
        min_length=1,
        max_length=150,
        description="Custom display name (1-150 characters).",
    )

    @field_validator("custom_display_name", mode="before")
    @classmethod
    def clean_custom_display_name(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Custom display name must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Custom display name cannot be empty.")
        if len(cleaned) > 150:
            raise ValueError("Custom display name cannot exceed 150 characters.")
        return cleaned


class SemanticSearchResponse(BaseModel):
    """Response returned by POST /api/certificates/semantic-search."""

    query: str
    total_results: int
    results: list[SemanticSearchResult]


class ReindexResponse(BaseModel):
    """Response returned by POST /api/certificates/reindex."""

    message: str
    indexed_count: int



class CertificateValidationAndExtractionResult(BaseModel):
    """Combined Groq AI classification and structured extraction result."""

    is_certificate: bool = Field(
        ...,
        description="True only if the document is genuinely a certificate.",
    )
    confidence: float | None = Field(
        default=None,
        description="Classification confidence score between 0 and 1.",
    )
    reason: str | None = Field(
        default=None,
        description="Brief explanation of the classification decision.",
    )
    extracted_fields: ExtractedCertificateFields | None = Field(
        default=None,
        description="Structured certificate fields when is_certificate is true.",
    )
