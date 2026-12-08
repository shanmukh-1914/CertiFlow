"""Authentication API routes for registration, login, OTP password reset, and profile access."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import User
from backend.services.rate_limit_service import rate_limit
from backend.schemas import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    MessageResponse,
    ResetPasswordRequest,
    TokenResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
    VerifyResetOTPRequest,
    VerifyResetOTPResponse,
)
from backend.services.auth_service import (
    CooldownActiveError,
    DuplicateEmailError,
    InvalidCurrentPasswordError,
    InvalidOTPError,
    InvalidResetTokenError,
    RateLimitExceededError,
    TooManyOTPAttemptsError,
    authenticate_user,
    change_user_password,
    create_access_token,
    ensure_user_owns_resource,
    get_current_user,
    register_user,
    request_password_reset_otp,
    reset_password_with_token,
    verify_password_reset_otp,
)
from backend.services.email_service import EmailDeliveryError

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


def _client_ip(request: Request) -> str:
    """Extract a stable client identifier for rate limiting."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
    description="Creates a new user account with an Argon2-hashed password.",
)
def register(payload: UserRegisterRequest, db: Session = Depends(get_db)) -> UserResponse:
    """Register a new user and reject duplicate email addresses."""
    try:
        user = register_user(
            db=db,
            full_name=payload.full_name,
            email=str(payload.email),
            password=payload.password,
        )
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return UserResponse.model_validate(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("auth_login", max_requests=5, window_seconds=60))],
    summary="Authenticate user and issue JWT",
    description="Validates email and password credentials and returns a JWT bearer token.",
)
def login(payload: UserLoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    """Authenticate an existing user and return a signed JWT access token."""
    user = authenticate_user(
        db=db,
        email=str(payload.email),
        password=payload.password,
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token, expires_in = create_access_token(
        subject=user.id,
        extra_claims={"email": user.email},
        token_version=user.token_version,
    )
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_in=expires_in,
        user=UserResponse.model_validate(user),
    )


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("auth_forgot_password", max_requests=3, window_seconds=900))],
    summary="Request password reset OTP",
    description="Sends a 6-digit verification code if the email is registered without disclosing account existence.",
)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> ForgotPasswordResponse:
    """Generate and email a password reset OTP subject to cooldown and rate limits."""
    try:
        cooldown_seconds = request_password_reset_otp(
            db=db,
            email=str(payload.email),
            client_ip=_client_ip(request),
        )
    except CooldownActiveError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except EmailDeliveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return ForgotPasswordResponse(
        message="If an account with that email exists, a 6-digit verification code has been sent.",
        cooldown_seconds=cooldown_seconds,
    )


@router.post(
    "/verify-reset-otp",
    response_model=VerifyResetOTPResponse,
    status_code=status.HTTP_200_OK,
    summary="Verify password reset OTP",
    description="Validates the 6-digit OTP and returns a single-use reset token.",
)
def verify_reset_otp(
    payload: VerifyResetOTPRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> VerifyResetOTPResponse:
    """Verify the submitted OTP code and issue a short-lived reset session token."""
    try:
        reset_token, expires_in_seconds = verify_password_reset_otp(
            db=db,
            email=str(payload.email),
            otp_code=payload.otp,
            client_ip=_client_ip(request),
        )
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except TooManyOTPAttemptsError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except InvalidOTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return VerifyResetOTPResponse(
        message="Verification code confirmed. Enter your new password.",
        reset_token=reset_token,
        expires_in_seconds=expires_in_seconds,
    )


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("auth_reset_password", max_requests=5, window_seconds=900))],
    summary="Reset password with verified token",
    description="Updates the user's password after OTP verification and invalidates active JWT sessions.",
)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Reset the user password and increment token_version to revoke prior tokens."""
    try:
        reset_password_with_token(
            db=db,
            email=str(payload.email),
            reset_token=payload.reset_token,
            new_password=payload.new_password,
            client_ip=_client_ip(request),
        )
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except InvalidResetTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return MessageResponse(
        message="Password reset successful. All previous sessions have been signed out.",
    )


@router.post(
    "/change-password",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Change authenticated user's password",
    description="Verifies current password, updates password hash, and invalidates existing JWT sessions.",
)
def change_password(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Change password for the currently authenticated user."""
    try:
        change_user_password(
            db=db,
            current_user=current_user,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
    except InvalidCurrentPasswordError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return MessageResponse(
        message="Password changed successfully. Please sign in again with your new password.",
    )


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get current user profile",
    description="Protected endpoint returning the authenticated user's own profile.",
)
def read_current_user(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return the profile of the currently authenticated user."""
    return UserResponse.model_validate(current_user)


@router.get(
    "/users/{user_id}",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get user profile by ID (owner only)",
    description="Protected endpoint enforcing that authenticated users can only read their own record.",
)
def read_own_user_by_id(
    user_id: int,
    current_user: User = Depends(get_current_user),
) -> UserResponse:
    """Return user profile only when user_id matches the authenticated user."""
    ensure_user_owns_resource(current_user, user_id)
    return UserResponse.model_validate(current_user)
