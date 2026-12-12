"""SQLAlchemy 2.x ORM models for CertiFlow."""

import secrets
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class User(Base):
    """Registered user account storing only hashed password credentials."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    token_version: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    public_slug: Mapped[str] = mapped_column(
        String(12),
        unique=True,
        index=True,
        default=lambda: secrets.token_urlsafe(9),
        nullable=False,
    )
    profile_public: Mapped[bool] = mapped_column(
        default=True,
        server_default="true",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    certificates: Mapped[list["Certificate"]] = relationship(
        "Certificate",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    password_reset_otps: Mapped[list["PasswordResetOTP"]] = relationship(
        "PasswordResetOTP",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<User(id={self.id!r}, email={self.email!r})>"


class Certificate(Base):
    """Uploaded certificate metadata associated with a user."""

    __tablename__ = "certificates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    public_id: Mapped[str] = mapped_column(
        String(16),
        unique=True,
        index=True,
        default=lambda: secrets.token_urlsafe(12),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    person_name: Mapped[str] = mapped_column(String(255), nullable=False)
    certificate_title: Mapped[str] = mapped_column(String(255), nullable=False)
    custom_display_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    organizer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    duration: Mapped[str | None] = mapped_column(String(100), nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    additional_details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    credential_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    verification_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    authenticity_verdict: Mapped[str | None] = mapped_column(
        String(30),
        default="not_checked",
        server_default="not_checked",
        nullable=True,
    )
    verification_status: Mapped[str] = mapped_column(
        String(50),
        default="pending",
        nullable=False,
        index=True,
    )
    extraction_status: Mapped[str] = mapped_column(
        String(30),
        default="queued",
        nullable=False,
    )
    extraction_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    user: Mapped["User"] = relationship(
        "User",
        back_populates="certificates",
    )
    authenticity_checks: Mapped[list["CertificateAuthenticityCheck"]] = relationship(
        "CertificateAuthenticityCheck",
        back_populates="certificate",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by=lambda: (
            CertificateAuthenticityCheck.checked_at.desc(),
            CertificateAuthenticityCheck.id.desc(),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Certificate(id={self.id!r}, user_id={self.user_id!r}, "
            f"title={self.certificate_title!r})>"
        )


class CertificateAuthenticityCheck(Base):
    """Persisted evidence and verdict from one certificate authenticity check."""

    __tablename__ = "certificate_authenticity_checks"
    __table_args__ = (
        CheckConstraint(
            "verdict IN ('authentic', 'mismatch', 'likely_fake', 'suspicious', 'unverifiable', 'error')",
            name="ck_certificate_authenticity_checks_verdict",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="ck_certificate_authenticity_checks_confidence",
        ),
        CheckConstraint(
            "method IN ('issuer_page', 'issuer_api', 'pdf_signature', 'forensics_only', 'none')",
            name="ck_certificate_authenticity_checks_method",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="ck_certificate_authenticity_checks_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    certificate_id: Mapped[int] = mapped_column(
        ForeignKey("certificates.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    verdict: Mapped[str] = mapped_column(String(30), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    method: Mapped[str] = mapped_column(String(50), nullable=False)
    issuer_key: Mapped[str | None] = mapped_column(String(50), nullable=True)
    credential_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verification_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    issuer_record: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    field_comparison: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    debug_details: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    signals: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    certificate: Mapped["Certificate"] = relationship(
        "Certificate",
        back_populates="authenticity_checks",
    )


class Category(Base):
    """Unique certificate category definition."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    category_name: Mapped[str] = mapped_column(
        String(100),
        unique=True,
        index=True,
        nullable=False,
    )

    def __repr__(self) -> str:
        return f"<Category(id={self.id!r}, category_name={self.category_name!r})>"


class PasswordResetOTP(Base):
    """Hashed one-time password record for email-based password reset."""

    __tablename__ = "password_reset_otps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    otp_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    reset_token_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )

    user: Mapped["User"] = relationship(
        "User",
        back_populates="password_reset_otps",
    )

    def __repr__(self) -> str:
        return f"<PasswordResetOTP(id={self.id!r}, user_id={self.user_id!r})>"

