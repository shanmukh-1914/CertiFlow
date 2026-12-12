"""Authentication service: password hashing, JWT tokens, OTP reset, and FastAPI dependencies."""

import logging
import os
import secrets
import threading
from collections import defaultdict, deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import PasswordResetOTP, User
from backend.services.email_service import send_password_reset_otp_email

load_dotenv()

logger = logging.getLogger(__name__)

_password_hasher = PasswordHasher()
_bearer_scheme = HTTPBearer(auto_error=False)
_ephemeral_dev_secret: str | None = None

OTP_EXPIRE_MINUTES = 10
OTP_RESEND_COOLDOWN_SECONDS = 60
MAX_OTP_ATTEMPTS = 5
RATE_LIMIT_WINDOW_SECONDS = 600
RATE_LIMIT_MAX_REQUESTS = 15

_rate_limit_lock = threading.Lock()
_ip_request_log: dict[str, deque[datetime]] = defaultdict(deque)
_email_cooldown_log: dict[str, datetime] = {}


class DuplicateEmailError(Exception):
    """Raised when attempting to register with an email that already exists."""


class RateLimitExceededError(Exception):
    """Raised when too many requests are sent within the rate limit window."""

    def __init__(self, message: str, retry_after_seconds: int = 60) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class CooldownActiveError(Exception):
    """Raised when an OTP resend is requested before the cooldown expires."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            f"Please wait {retry_after_seconds} seconds before requesting another OTP."
        )
        self.retry_after_seconds = retry_after_seconds


class InvalidOTPError(Exception):
    """Raised when an OTP is missing, expired, already used, or incorrect."""


class TooManyOTPAttemptsError(Exception):
    """Raised when incorrect OTP verification attempts exceed the allowed maximum."""


class InvalidResetTokenError(Exception):
    """Raised when a password reset session token is invalid, expired, or already used."""


class InvalidCurrentPasswordError(Exception):
    """Raised when the provided current password does not match the user's stored hash."""


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _ensure_utc(value: datetime) -> datetime:
    """Normalize naive SQLite datetimes to timezone-aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def reset_rate_limiters() -> None:
    """Clear in-memory rate limit and cooldown state (intended for tests)."""
    with _rate_limit_lock:
        _ip_request_log.clear()
        _email_cooldown_log.clear()


def _enforce_ip_rate_limit(client_ip: str, now: datetime) -> None:
    """Apply a sliding-window per-IP rate limit across password-reset endpoints."""
    key = (client_ip or "unknown").strip() or "unknown"
    cutoff = now - timedelta(seconds=RATE_LIMIT_WINDOW_SECONDS)
    with _rate_limit_lock:
        timestamps = _ip_request_log[key]
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()
        if len(timestamps) >= RATE_LIMIT_MAX_REQUESTS:
            retry_after = max(
                1,
                int((timestamps[0] + timedelta(seconds=RATE_LIMIT_WINDOW_SECONDS) - now).total_seconds()),
            )
            raise RateLimitExceededError(
                "Too many password reset requests. Please try again later.",
                retry_after_seconds=retry_after,
            )
        timestamps.append(now)


def _get_jwt_secret_key() -> str:
    """Return the configured JWT secret key, failing fast in production if missing."""
    global _ephemeral_dev_secret

    configured_secret = os.getenv("JWT_SECRET_KEY", "").strip()
    if configured_secret:
        return configured_secret

    app_env = os.getenv("APP_ENV", "development").strip().lower()
    if app_env == "production":
        raise RuntimeError("JWT_SECRET_KEY environment variable must be set in production.")

    if _ephemeral_dev_secret is None:
        logger.warning(
            "JWT_SECRET_KEY is not set; using an ephemeral secret for %s mode.",
            app_env,
        )
        _ephemeral_dev_secret = secrets.token_urlsafe(32)
    return _ephemeral_dev_secret


def _get_jwt_algorithm() -> str:
    """Return the configured JWT signing algorithm."""
    return os.getenv("JWT_ALGORITHM", "HS256").strip() or "HS256"


def _get_access_token_expire_minutes() -> int:
    """Return the configured access token expiration duration in minutes."""
    raw_value = os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60").strip()
    try:
        minutes = int(raw_value)
    except ValueError as exc:
        raise RuntimeError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be a valid integer.") from exc
    if minutes <= 0:
        raise RuntimeError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be greater than zero.")
    return minutes


def normalize_email(email: str) -> str:
    """Normalize email addresses consistently for lookup and uniqueness checks."""
    return email.strip().lower()


def generate_unique_public_slug(db: Session) -> str:
    """Generate an unused 12-character URL-safe profile slug."""
    while True:
        slug = secrets.token_urlsafe(9)
        if db.scalar(select(User.id).where(User.public_slug == slug)) is None:
            return slug


def hash_password(plain_password: str) -> str:
    """Hash a plain-text password or secret using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plain-text password or secret against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    subject: str | int,
    extra_claims: dict[str, Any] | None = None,
    expires_delta: timedelta | None = None,
    token_version: int = 0,
) -> tuple[str, int]:
    """Create a signed JWT access token and return (token, expires_in_seconds)."""
    now = utc_now()
    lifetime = expires_delta or timedelta(minutes=_get_access_token_expire_minutes())
    expire_at = now + lifetime

    payload: dict[str, Any] = {
        "sub": str(subject),
        "type": "access",
        "tv": token_version,
        "iat": now,
        "exp": expire_at,
    }
    if extra_claims:
        payload.update(extra_claims)

    token = jwt.encode(
        payload,
        _get_jwt_secret_key(),
        algorithm=_get_jwt_algorithm(),
    )
    return token, int(lifetime.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT access token."""
    payload = jwt.decode(
        token,
        _get_jwt_secret_key(),
        algorithms=[_get_jwt_algorithm()],
        options={"require": ["sub", "exp", "type", "tv"]},
    )
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Invalid token type.")
    return payload


def get_user_by_email(db: Session, email: str) -> User | None:
    """Fetch a user by normalized email address."""
    normalized = normalize_email(email)
    return db.scalar(select(User).where(User.email == normalized))


def register_user(db: Session, full_name: str, email: str, password: str) -> User:
    """Create a new user with a securely hashed password."""
    normalized_email = normalize_email(email)
    if get_user_by_email(db, normalized_email) is not None:
        raise DuplicateEmailError("A user with this email address already exists.")

    user = User(
        full_name=full_name.strip(),
        email=normalized_email,
        password_hash=hash_password(password),
        public_slug=generate_unique_public_slug(db),
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateEmailError("A user with this email address already exists.") from exc

    db.refresh(user)
    return user


def authenticate_user(db: Session, email: str, password: str) -> User | None:
    """Validate user credentials and return the User if valid, otherwise None."""
    user = get_user_by_email(db, email)
    if user is None:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def generate_otp_code() -> str:
    """Generate a cryptographically secure random 6-digit numeric OTP."""
    return f"{secrets.randbelow(1_000_000):06d}"


def request_password_reset_otp(
    db: Session,
    email: str,
    client_ip: str = "unknown",
    email_sender: Callable[[str, str, int], None] | None = None,
) -> int:
    """Create and send a 6-digit reset OTP while enforcing cooldown and avoiding email enumeration."""
    sender = email_sender or send_password_reset_otp_email
    now = utc_now()
    _enforce_ip_rate_limit(client_ip, now)

    normalized_email = normalize_email(email)
    cooldown_cutoff = now - timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)

    with _rate_limit_lock:
        last_requested = _email_cooldown_log.get(normalized_email)
        if last_requested is not None and last_requested > cooldown_cutoff:
            retry_after = max(
                1,
                int((last_requested + timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS) - now).total_seconds()),
            )
            raise CooldownActiveError(retry_after)

    user = get_user_by_email(db, normalized_email)
    if user is not None:
        latest_otp = db.scalar(
            select(PasswordResetOTP)
            .where(PasswordResetOTP.user_id == user.id)
            .order_by(PasswordResetOTP.created_at.desc(), PasswordResetOTP.id.desc())
        )
        if latest_otp is not None and _ensure_utc(latest_otp.created_at) > cooldown_cutoff:
            retry_after = max(
                1,
                int(
                    (
                        _ensure_utc(latest_otp.created_at)
                        + timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)
                        - now
                    ).total_seconds()
                ),
            )
            with _rate_limit_lock:
                _email_cooldown_log[normalized_email] = _ensure_utc(latest_otp.created_at)
            raise CooldownActiveError(retry_after)

    with _rate_limit_lock:
        _email_cooldown_log[normalized_email] = now

    if user is None:
        return OTP_RESEND_COOLDOWN_SECONDS

    active_otps = db.scalars(
        select(PasswordResetOTP).where(
            PasswordResetOTP.user_id == user.id,
            PasswordResetOTP.used_at.is_(None),
        )
    ).all()
    for existing in active_otps:
        existing.used_at = now
        existing.reset_token_hash = None

    otp_code = generate_otp_code()
    otp_record = PasswordResetOTP(
        user_id=user.id,
        otp_hash=hash_password(otp_code),
        attempts=0,
        max_attempts=MAX_OTP_ATTEMPTS,
        expires_at=now + timedelta(minutes=OTP_EXPIRE_MINUTES),
    )
    db.add(otp_record)
    db.commit()
    db.refresh(otp_record)

    try:
        sender(user.email, otp_code, OTP_EXPIRE_MINUTES)
    except Exception:
        db.delete(otp_record)
        db.commit()
        with _rate_limit_lock:
            _email_cooldown_log.pop(normalized_email, None)
        raise

    return OTP_RESEND_COOLDOWN_SECONDS


def verify_password_reset_otp(
    db: Session,
    email: str,
    otp_code: str,
    client_ip: str = "unknown",
) -> tuple[str, int]:
    """Verify a 6-digit OTP and issue a single-use password reset token."""
    now = utc_now()
    _enforce_ip_rate_limit(client_ip, now)

    user = get_user_by_email(db, email)
    if user is None:
        raise InvalidOTPError("Invalid or expired verification code.")

    otp_record = db.scalar(
        select(PasswordResetOTP)
        .where(
            PasswordResetOTP.user_id == user.id,
            PasswordResetOTP.used_at.is_(None),
        )
        .order_by(PasswordResetOTP.created_at.desc(), PasswordResetOTP.id.desc())
    )
    if otp_record is None:
        raise InvalidOTPError("Invalid or expired verification code.")

    if _ensure_utc(otp_record.expires_at) <= now:
        otp_record.used_at = now
        otp_record.reset_token_hash = None
        db.commit()
        raise InvalidOTPError("Invalid or expired verification code.")

    if otp_record.verified_at is not None:
        raise InvalidOTPError("Invalid or expired verification code.")

    if otp_record.attempts >= otp_record.max_attempts:
        otp_record.used_at = now
        db.commit()
        raise TooManyOTPAttemptsError(
            "Too many incorrect OTP attempts. Please request a new verification code."
        )

    if not verify_password(otp_code.strip(), otp_record.otp_hash):
        otp_record.attempts += 1
        exceeded = otp_record.attempts >= otp_record.max_attempts
        if exceeded:
            otp_record.used_at = now
        db.commit()
        if exceeded:
            raise TooManyOTPAttemptsError(
                "Too many incorrect OTP attempts. Please request a new verification code."
            )
        raise InvalidOTPError("Invalid or expired verification code.")

    reset_token = secrets.token_urlsafe(32)
    otp_record.verified_at = now
    otp_record.reset_token_hash = hash_password(reset_token)
    otp_record.expires_at = now + timedelta(minutes=OTP_EXPIRE_MINUTES)
    db.commit()

    return reset_token, OTP_EXPIRE_MINUTES * 60


def reset_password_with_token(
    db: Session,
    email: str,
    reset_token: str,
    new_password: str,
    client_ip: str = "unknown",
) -> None:
    """Update the user's password after OTP verification and invalidate active JWT sessions."""
    now = utc_now()
    _enforce_ip_rate_limit(client_ip, now)

    user = get_user_by_email(db, email)
    if user is None:
        raise InvalidResetTokenError(
            "Invalid or expired password reset session. Please verify a new OTP."
        )

    otp_record = db.scalar(
        select(PasswordResetOTP)
        .where(
            PasswordResetOTP.user_id == user.id,
            PasswordResetOTP.used_at.is_(None),
            PasswordResetOTP.verified_at.is_not(None),
            PasswordResetOTP.reset_token_hash.is_not(None),
        )
        .order_by(PasswordResetOTP.created_at.desc(), PasswordResetOTP.id.desc())
    )
    if otp_record is None or otp_record.reset_token_hash is None:
        raise InvalidResetTokenError(
            "Invalid or expired password reset session. Please verify a new OTP."
        )

    if _ensure_utc(otp_record.expires_at) <= now:
        otp_record.used_at = now
        otp_record.reset_token_hash = None
        db.commit()
        raise InvalidResetTokenError(
            "Invalid or expired password reset session. Please verify a new OTP."
        )

    if not verify_password(reset_token, otp_record.reset_token_hash):
        raise InvalidResetTokenError(
            "Invalid or expired password reset session. Please verify a new OTP."
        )

    user.password_hash = hash_password(new_password)
    user.token_version += 1

    remaining_otps = db.scalars(
        select(PasswordResetOTP).where(
            PasswordResetOTP.user_id == user.id,
            PasswordResetOTP.used_at.is_(None),
        )
    ).all()
    for record in remaining_otps:
        record.used_at = now
        record.reset_token_hash = None

    db.commit()


def change_user_password(
    db: Session,
    current_user: User,
    current_password: str,
    new_password: str,
) -> None:
    """Verify current password, update Argon2id hash, and increment token_version."""
    if not verify_password(current_password, current_user.password_hash):
        raise InvalidCurrentPasswordError("Current password is incorrect.")

    current_user.password_hash = hash_password(new_password)
    current_user.token_version += 1
    db.commit()


def _credentials_exception() -> HTTPException:
    """Build a standard 401 Unauthorized exception for invalid/missing bearer auth."""
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency that resolves and validates the authenticated User and token version."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _credentials_exception()

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
        token_version = int(payload["tv"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError) as exc:
        raise _credentials_exception() from exc

    user = db.get(User, user_id)
    if user is None or token_version != user.token_version:
        raise _credentials_exception()
    return user


def ensure_user_owns_resource(current_user: User, owner_user_id: int) -> None:
    """Verify the authenticated user owns the requested resource."""
    if current_user.id != owner_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this user's data.",
        )
