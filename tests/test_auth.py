"""Automated tests for Phase 4 user registration, JWT login, and route protection."""

from collections.abc import Generator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import User
from backend.services.auth_service import create_access_token


@pytest.fixture()
def auth_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    """Provide a FastAPI TestClient wired to an isolated temporary SQLite database."""
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-auth-suite-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")

    db_file = tmp_path / "test_auth.db"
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
            yield client, testing_session_local
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def _register_user(
    client: TestClient,
    full_name: str = "Ada Lovelace",
    email: str = "ada@example.com",
    password: str = "StrongPass123!",
):
    return client.post(
        "/api/auth/register",
        json={
            "full_name": full_name,
            "email": email,
            "password": password,
        },
    )


def _login_user(
    client: TestClient,
    email: str = "ada@example.com",
    password: str = "StrongPass123!",
):
    return client.post(
        "/api/auth/login",
        json={
            "email": email,
            "password": password,
        },
    )


def test_register_user_success(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """User registration should create a user with an Argon2 hash and omit secrets."""
    client, session_factory = auth_client
    response = _register_user(client)

    assert response.status_code == 201
    data = response.json()
    assert data["full_name"] == "Ada Lovelace"
    assert data["email"] == "ada@example.com"
    assert isinstance(data["id"], int)
    assert "created_at" in data
    assert "password" not in data
    assert "password_hash" not in data

    with session_factory() as db:
        stored_user = db.scalar(select(User).where(User.email == "ada@example.com"))
        assert stored_user is not None
        assert stored_user.password_hash != "StrongPass123!"
        assert stored_user.password_hash.startswith("$argon2")


def test_register_rejects_password_missing_strength_requirements(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, session_factory = auth_client

    response = _register_user(
        client,
        email="weak-password@example.com",
        password="lowercase123",
    )

    assert response.status_code == 422
    with session_factory() as db:
        assert db.scalar(select(User).where(User.email == "weak-password@example.com")) is None


def test_register_duplicate_email_fails(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Registering with an already-registered email (case-insensitive) should return 409."""
    client, _ = auth_client
    first = _register_user(client, email="ada@example.com")
    assert first.status_code == 201

    duplicate = _register_user(client, full_name="Ada Clone", email="ADA@EXAMPLE.COM")
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json()["detail"].lower()


def test_login_success(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Valid credentials should return a bearer JWT and user metadata."""
    client, _ = auth_client
    reg = _register_user(client)
    assert reg.status_code == 201

    login_res = _login_user(client, email="ADA@example.com")
    assert login_res.status_code == 200
    body = login_res.json()
    assert body["token_type"] == "bearer"
    assert isinstance(body["access_token"], str) and len(body["access_token"]) > 20
    assert body["expires_in"] == 3600
    assert body["user"]["email"] == "ada@example.com"
    assert "password_hash" not in body["user"]


def test_login_incorrect_password_and_unknown_email(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Invalid password or unknown email should return 401 Unauthorized."""
    client, _ = auth_client
    _register_user(client)

    wrong_pw = _login_user(client, password="WrongPassword!")
    assert wrong_pw.status_code == 401

    unknown_email = _login_user(client, email="nobody@example.com")
    assert unknown_email.status_code == 401


def test_protected_route_without_authentication(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Protected routes must reject missing, malformed, or expired tokens with 401."""
    client, _ = auth_client

    missing = client.get("/api/auth/me")
    assert missing.status_code == 401

    invalid = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer not-a-valid-jwt-token"},
    )
    assert invalid.status_code == 401

    expired_token, _ = create_access_token(
        subject=1,
        expires_delta=timedelta(seconds=-10),
    )
    expired = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert expired.status_code == 401


def test_protected_route_with_valid_authentication(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Protected /api/auth/me should return the authenticated user's profile."""
    client, _ = auth_client
    _register_user(client)
    login_res = _login_user(client)
    token = login_res.json()["access_token"]

    me_res = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "ada@example.com"
    assert me_res.json()["full_name"] == "Ada Lovelace"


def test_user_can_only_access_own_data(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Authenticated users can read their own user ID but receive 403 for another user's ID."""
    client, _ = auth_client
    user_a = _register_user(client, full_name="Alice", email="alice@example.com").json()
    user_b = _register_user(client, full_name="Bob", email="bob@example.com").json()

    token_a = _login_user(client, email="alice@example.com").json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}

    own_res = client.get(f"/api/auth/users/{user_a['id']}", headers=headers_a)
    assert own_res.status_code == 200
    assert own_res.json()["email"] == "alice@example.com"

    other_res = client.get(f"/api/auth/users/{user_b['id']}", headers=headers_a)
    assert other_res.status_code == 403


def test_root_and_health_endpoints_still_work(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Existing root and health endpoints must continue returning 200."""
    client, _ = auth_client

    root = client.get("/")
    assert root.status_code == 200
    assert root.json() == {
        "message": "Welcome to CertiFlow API",
        "status": "running",
        "version": "1.0.0",
    }

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "healthy"


def test_cors_preflight_allows_frontend_origin(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """CORS preflight requests from the frontend dev server should succeed."""
    client, _ = auth_client
    preflight = client.options(
        "/api/auth/login",
        headers={
            "Origin": "http://127.0.0.1:5500",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://127.0.0.1:5500"


def test_change_password_requires_authentication(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Unauthenticated POST /api/auth/change-password must return 401."""
    client, _ = auth_client
    res = client.post(
        "/api/auth/change-password",
        json={
            "current_password": "StrongPass123!",
            "new_password": "NewStrongPass456@",
            "confirm_password": "NewStrongPass456@",
        },
    )
    assert res.status_code == 401


def test_change_password_incorrect_current_password(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Incorrect current password must return 400 and leave password unchanged."""
    client, _ = auth_client
    _register_user(client, password="StrongPass123!")
    token = _login_user(client, password="StrongPass123!").json()["access_token"]

    res = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "current_password": "WrongCurrentPassword!",
            "new_password": "NewStrongPass456@",
            "confirm_password": "NewStrongPass456@",
        },
    )
    assert res.status_code == 400
    assert _login_user(client, password="StrongPass123!").status_code == 200


def test_change_password_success_and_invalidates_existing_tokens(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Successful password change updates hash, invalidates old JWTs, and allows new login."""
    client, _ = auth_client
    _register_user(client, password="StrongPass123!")
    old_token = _login_user(client, password="StrongPass123!").json()["access_token"]

    res = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {old_token}"},
        json={
            "current_password": "StrongPass123!",
            "new_password": "NewStrongPass456@",
            "confirm_password": "NewStrongPass456@",
        },
    )
    assert res.status_code == 200

    # Existing JWT invalidated via token_version increment
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code
        == 401
    )

    # Old password no longer works; new password works
    assert _login_user(client, password="StrongPass123!").status_code == 401
    new_login = _login_user(client, password="NewStrongPass456@")
    assert new_login.status_code == 200
    new_token = new_login.json()["access_token"]
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code
        == 200
    )

