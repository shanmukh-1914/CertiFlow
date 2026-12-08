"""Automated tests for Forgot Password, Email OTP verification, rate limiting, and token invalidation."""

from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import PasswordResetOTP, User
from backend.services import auth_service


@pytest.fixture()
def otp_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session], list[dict[str, object]]], None, None]:
    """Provide an isolated DB, TestClient, and mocked email delivery collector."""
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-otp-suite-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")

    auth_service.reset_rate_limiters()

    sent_emails: list[dict[str, object]] = []

    def fake_send_otp_email(recipient_email: str, otp_code: str, expires_minutes: int = 10) -> None:
        sent_emails.append(
            {
                "recipient": recipient_email,
                "otp": otp_code,
                "expires_minutes": expires_minutes,
            }
        )

    monkeypatch.setattr(auth_service, "send_password_reset_otp_email", fake_send_otp_email)

    db_file = tmp_path / "test_otp.db"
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
            yield client, testing_session_local, sent_emails
    finally:
        auth_service.reset_rate_limiters()
        app.dependency_overrides.clear()
        test_engine.dispose()


def _create_and_login_user(
    client: TestClient,
    email: str = "ada@example.com",
    password: str = "StrongPass123!",
) -> str:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": "Ada Lovelace", "email": email, "password": password},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def test_otp_generation_hashed_storage_and_non_enumeration(
    otp_env: tuple[TestClient, sessionmaker[Session], list[dict[str, object]]],
) -> None:
    """Forgot-password sends a 6-digit OTP, hashes it in SQLite, and hides account existence."""
    client, session_factory, sent_emails = otp_env
    _create_and_login_user(client, email="ada@example.com")

    unknown_res = client.post(
        "/api/auth/forgot-password",
        json={"email": "unregistered@example.com"},
    )
    known_res = client.post(
        "/api/auth/forgot-password",
        json={"email": "ada@example.com"},
    )

    assert unknown_res.status_code == 200
    assert known_res.status_code == 200
    assert unknown_res.json() == known_res.json()
    assert known_res.json()["cooldown_seconds"] == 60

    assert len(sent_emails) == 1
    otp_code = str(sent_emails[0]["otp"])
    assert len(otp_code) == 6 and otp_code.isdigit()
    assert sent_emails[0]["recipient"] == "ada@example.com"

    with session_factory() as db:
        otp_record = db.scalar(select(PasswordResetOTP))
        assert otp_record is not None
        assert otp_record.otp_hash != otp_code
        assert otp_record.otp_hash.startswith("$argon2")


def test_otp_resend_cooldown_enforced_and_invalidates_previous_otp(
    otp_env: tuple[TestClient, sessionmaker[Session], list[dict[str, object]]],
) -> None:
    """Requests within 60s return 429; after cooldown, a new OTP invalidates the old one."""
    client, session_factory, sent_emails = otp_env
    _create_and_login_user(client, email="ada@example.com")

    first = client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})
    assert first.status_code == 200
    first_otp = str(sent_emails[0]["otp"])

    cooldown_hit = client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})
    assert cooldown_hit.status_code == 429
    assert "Retry-After" in cooldown_hit.headers

    # Simulate cooldown elapsed in memory and DB
    auth_service.reset_rate_limiters()
    with session_factory() as db:
        record = db.scalar(select(PasswordResetOTP))
        assert record is not None
        record.created_at = datetime.now(timezone.utc) - timedelta(seconds=65)
        db.commit()

    second = client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})
    assert second.status_code == 200
    assert len(sent_emails) == 2
    second_otp = str(sent_emails[1]["otp"])

    # Old OTP must no longer work
    old_verify = client.post(
        "/api/auth/verify-reset-otp",
        json={"email": "ada@example.com", "otp": first_otp},
    )
    assert old_verify.status_code == 400

    new_verify = client.post(
        "/api/auth/verify-reset-otp",
        json={"email": "ada@example.com", "otp": second_otp},
    )
    assert new_verify.status_code == 200


def test_otp_expiry_after_10_minutes(
    otp_env: tuple[TestClient, sessionmaker[Session], list[dict[str, object]]],
) -> None:
    """Expired OTPs (> 10 minutes old) must be rejected."""
    client, session_factory, sent_emails = otp_env
    _create_and_login_user(client, email="ada@example.com")

    res = client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})
    assert res.status_code == 200
    otp_code = str(sent_emails[0]["otp"])

    with session_factory() as db:
        record = db.scalar(select(PasswordResetOTP))
        assert record is not None
        record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    verify = client.post(
        "/api/auth/verify-reset-otp",
        json={"email": "ada@example.com", "otp": otp_code},
    )
    assert verify.status_code == 400


def test_incorrect_otp_attempt_limit_locks_otp(
    otp_env: tuple[TestClient, sessionmaker[Session], list[dict[str, object]]],
) -> None:
    """Exceeding max incorrect OTP attempts locks the OTP even if the real OTP is later entered."""
    client, _, sent_emails = otp_env
    _create_and_login_user(client, email="ada@example.com")

    client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})
    real_otp = str(sent_emails[0]["otp"])
    wrong_otp = "000000" if real_otp != "000000" else "999999"

    for attempt in range(auth_service.MAX_OTP_ATTEMPTS - 1):
        fail_res = client.post(
            "/api/auth/verify-reset-otp",
            json={"email": "ada@example.com", "otp": wrong_otp},
        )
        assert fail_res.status_code == 400, f"Attempt {attempt + 1} should return 400"

    lockout_res = client.post(
        "/api/auth/verify-reset-otp",
        json={"email": "ada@example.com", "otp": wrong_otp},
    )
    assert lockout_res.status_code == 429

    # Real OTP must now be rejected because the OTP record was locked/invalidated
    after_lockout = client.post(
        "/api/auth/verify-reset-otp",
        json={"email": "ada@example.com", "otp": real_otp},
    )
    assert after_lockout.status_code == 400


def test_successful_password_reset_invalidates_otp_and_existing_tokens(
    otp_env: tuple[TestClient, sessionmaker[Session], list[dict[str, object]]],
) -> None:
    """Password reset requires verified OTP, prevents reuse, and invalidates prior JWTs."""
    client, _, sent_emails = otp_env
    old_token = _create_and_login_user(
        client,
        email="ada@example.com",
        password="OldStrongPassword1!",
    )

    # Confirm old token works before reset
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code
        == 200
    )

    # Reset without verifying OTP must fail
    bypass_res = client.post(
        "/api/auth/reset-password",
        json={
            "email": "ada@example.com",
            "reset_token": "not-a-verified-reset-token-123456",
            "new_password": "NewStrongPassword2@",
            "confirm_password": "NewStrongPassword2@",
        },
    )
    assert bypass_res.status_code == 400

    # Request and verify OTP
    req_res = client.post("/api/auth/forgot-password", json={"email": "ada@example.com"})
    assert req_res.status_code == 200
    otp_code = str(sent_emails[0]["otp"])

    verify_res = client.post(
        "/api/auth/verify-reset-otp",
        json={"email": "ada@example.com", "otp": otp_code},
    )
    assert verify_res.status_code == 200
    reset_token = verify_res.json()["reset_token"]

    # OTP cannot be verified a second time
    otp_reuse = client.post(
        "/api/auth/verify-reset-otp",
        json={"email": "ada@example.com", "otp": otp_code},
    )
    assert otp_reuse.status_code == 400

    # Weak password must be rejected
    weak_res = client.post(
        "/api/auth/reset-password",
        json={
            "email": "ada@example.com",
            "reset_token": reset_token,
            "new_password": "weak",
            "confirm_password": "weak",
        },
    )
    assert weak_res.status_code == 422

    # Valid password reset
    reset_res = client.post(
        "/api/auth/reset-password",
        json={
            "email": "ada@example.com",
            "reset_token": reset_token,
            "new_password": "NewStrongPassword2@",
            "confirm_password": "NewStrongPassword2@",
        },
    )
    assert reset_res.status_code == 200

    # Reset token cannot be reused
    token_reuse = client.post(
        "/api/auth/reset-password",
        json={
            "email": "ada@example.com",
            "reset_token": reset_token,
            "new_password": "AnotherStrongPassword3#",
            "confirm_password": "AnotherStrongPassword3#",
        },
    )
    assert token_reuse.status_code == 400

    # Old JWT must be invalidated by token_version increment
    old_token_check = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {old_token}"},
    )
    assert old_token_check.status_code == 401

    # Old password fails; new password succeeds and issues a valid new JWT
    old_login = client.post(
        "/api/auth/login",
        json={"email": "ada@example.com", "password": "OldStrongPassword1!"},
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/api/auth/login",
        json={"email": "ada@example.com", "password": "NewStrongPassword2@"},
    )
    assert new_login.status_code == 200
    new_token = new_login.json()["access_token"]
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code
        == 200
    )


def test_ip_rate_limiting_protects_reset_endpoints(
    otp_env: tuple[TestClient, sessionmaker[Session], list[dict[str, object]]],
) -> None:
    """Excessive reset requests from the same client IP should trigger 429 rate limiting."""
    client, _, _ = otp_env

    for idx in range(min(3, auth_service.RATE_LIMIT_MAX_REQUESTS)):
        res = client.post(
            "/api/auth/forgot-password",
            json={"email": f"user{idx}@example.com"},
        )
        assert res.status_code == 200

    blocked = client.post(
        "/api/auth/forgot-password",
        json={"email": "overflow@example.com"},
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_safe_migration_preserves_existing_users_and_certificates(tmp_path: Path) -> None:
    """init_db should add token_version and password_reset_otps without losing existing rows."""
    db_file = tmp_path / "legacy_certiflow.db"
    legacy_engine = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)

    try:
        with legacy_engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY,
                        full_name VARCHAR(255) NOT NULL,
                        email VARCHAR(255) NOT NULL UNIQUE,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE certificates (
                        id INTEGER PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        person_name VARCHAR(255) NOT NULL,
                        certificate_title VARCHAR(255) NOT NULL,
                        file_path VARCHAR(500) NOT NULL,
                        verification_status VARCHAR(50) NOT NULL,
                        created_at DATETIME NOT NULL,
                        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    INSERT INTO users (id, full_name, email, password_hash, created_at)
                    VALUES (1, 'Legacy User', 'legacy@example.com', 'argon2_hash', '2026-01-01 00:00:00')
                    """
                )
            )
            conn.execute(
                text(
                    """
                    INSERT INTO certificates (id, user_id, person_name, certificate_title, file_path, verification_status, created_at)
                    VALUES (1, 1, 'Legacy User', 'Legacy Cert', 'backend/uploads/legacy.pdf', 'verified', '2026-01-01 00:00:00')
                    """
                )
            )

        init_db(legacy_engine)

        inspector = inspect(legacy_engine)
        user_cols = {col["name"] for col in inspector.get_columns("users")}
        assert "token_version" in user_cols
        assert "password_reset_otps" in set(inspector.get_table_names())

        with legacy_engine.connect() as conn:
            user_row = conn.execute(
                text("SELECT email, token_version FROM users WHERE id = 1")
            ).fetchone()
            cert_row = conn.execute(
                text("SELECT certificate_title FROM certificates WHERE id = 1")
            ).fetchone()
            assert user_row == ("legacy@example.com", 0)
            assert cert_row == ("Legacy Cert",)
    finally:
        legacy_engine.dispose()

