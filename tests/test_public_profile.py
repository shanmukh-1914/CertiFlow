"""Tests for authenticated public-profile management and privacy boundaries."""

import io
from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate, CertificateAuthenticityCheck, User

_PASSWORD = "StrongPassword1!"


@pytest.fixture()
def profile_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session], Path], None, None]:
    """Provide an isolated API database and uploads directory."""
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-public-profiles-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("PUBLIC_PROFILE_BASE_URL", "https://certiflow.example")
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'profiles.db').as_posix()}")
    init_db(engine)
    test_sessions = sessionmaker(
        bind=engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def override_get_db() -> Generator[Session, None, None]:
        db = test_sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client, test_sessions, upload_dir
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _register_and_login(client: TestClient, email: str, name: str = "Ada Lovelace") -> str:
    registration = client.post(
        "/api/auth/register",
        json={"full_name": name, "email": email, "password": _PASSWORD},
    )
    assert registration.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": _PASSWORD},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _add_certificate(
    session_factory: sessionmaker[Session],
    user_id: int,
    upload_dir: Path,
    *,
    title: str,
    verdict: str,
    review_status: str = "verified",
    verification_url: str | None = None,
    checked: bool = False,
) -> Certificate:
    file_path = upload_dir / f"{title.replace(' ', '-')}.png"
    Image.new("RGB", (16, 16), "#FFFFFF").save(file_path, format="PNG")
    with session_factory() as db:
        certificate = Certificate(
            user_id=user_id,
            person_name="Ada Lovelace",
            certificate_title=title,
            custom_display_name=None,
            organizer="Example Issuer",
            category="Training",
            file_path=str(file_path),
            verification_status=review_status,
            authenticity_verdict=verdict,
            verification_url=verification_url,
        )
        db.add(certificate)
        db.flush()
        if checked:
            db.add(
                CertificateAuthenticityCheck(
                    certificate_id=certificate.id,
                    verdict=verdict,
                    confidence=1.0 if verdict == "authentic" else 0.0,
                    method="issuer_api",
                    issuer_key="credly",
                    verification_url=verification_url,
                    summary="Test issuer check.",
                    status="completed",
                    checked_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
                )
            )
        db.commit()
        db.refresh(certificate)
        return certificate


def test_registration_generates_unique_public_slugs(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, _, _ = profile_env
    first_token = _register_and_login(client, "ada-one@example.com")
    second_token = _register_and_login(client, "ada-two@example.com", "Grace Hopper")

    first = client.get("/api/profile/me", headers=_headers(first_token))
    second = client.get("/api/profile/me", headers=_headers(second_token))
    assert first.status_code == second.status_code == 200
    first_slug = first.json()["public_slug"]
    second_slug = second.json()["public_slug"]
    assert len(first_slug) == len(second_slug) == 12
    assert first_slug != second_slug
    assert first.json()["profile_public"] is True
    assert first.json()["profile_url"] == (
        f"https://certiflow.example/profile.html?u={first_slug}"
    )


def test_profile_management_endpoints_require_authentication(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, _, _ = profile_env
    assert client.get("/api/profile/me").status_code == 401
    assert client.patch("/api/profile/me", json={"profile_public": False}).status_code == 401
    assert client.post("/api/profile/me/regenerate-link").status_code == 401
    assert client.get("/api/profile/me/qr.png").status_code == 401
    assert client.get("/api/profile/me/card.png").status_code == 401


def test_regenerating_link_invalidates_old_slug(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, _, _ = profile_env
    token = _register_and_login(client, "regenerate@example.com")
    original = client.get("/api/profile/me", headers=_headers(token)).json()
    assert client.get(f"/api/public/profiles/{original['public_slug']}").status_code == 200

    regenerated = client.post(
        "/api/profile/me/regenerate-link",
        headers=_headers(token),
    )
    assert regenerated.status_code == 200
    new_slug = regenerated.json()["public_slug"]
    assert new_slug != original["public_slug"]
    assert client.get(f"/api/public/profiles/{original['public_slug']}").status_code == 404
    assert client.get(f"/api/public/profiles/{new_slug}").status_code == 200


def test_private_profile_returns_not_found(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, session_factory, upload_dir = profile_env
    token = _register_and_login(client, "private@example.com")
    profile = client.get("/api/profile/me", headers=_headers(token)).json()
    slug = profile["public_slug"]
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "private@example.com"))
        assert user is not None
        certificate = _add_certificate(
            session_factory,
            user.id,
            upload_dir,
            title="Private Certificate",
            verdict="authentic",
        )

    response = client.patch(
        "/api/profile/me",
        headers=_headers(token),
        json={"profile_public": False},
    )
    assert response.status_code == 200
    assert response.json()["profile_public"] is False
    assert client.get(f"/api/public/profiles/{slug}").status_code == 404
    assert client.get(
        f"/api/public/profiles/{slug}/certificates/{certificate.public_id}/thumbnail"
    ).status_code == 404


def test_public_profile_endpoint_is_rate_limited(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _ = profile_env
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    token = _register_and_login(client, "rate-limit@example.com")
    slug = client.get("/api/profile/me", headers=_headers(token)).json()["public_slug"]

    for _ in range(60):
        response = client.get(f"/api/public/profiles/{slug}")
        assert response.status_code == 200
    assert client.get(f"/api/public/profiles/{slug}").status_code == 429


def test_public_profile_filters_verdicts_and_exposes_only_safe_fields(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, session_factory, upload_dir = profile_env
    token = _register_and_login(client, "safe-profile@example.com")
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "safe-profile@example.com"))
        assert user is not None
        user_id = user.id

    authentic = _add_certificate(
        session_factory,
        user_id,
        upload_dir,
        title="Issuer Confirmed",
        verdict="authentic",
        verification_url="https://www.credly.com/badges/example/public_url",
        checked=True,
    )
    self_declared = _add_certificate(
        session_factory,
        user_id,
        upload_dir,
        title="Self Declared",
        verdict="unverifiable",
    )
    excluded = [
        ("Mismatch", "mismatch", "verified"),
        ("Likely Fake", "likely_fake", "verified"),
        ("Suspicious", "suspicious", "verified"),
        ("Error", "error", "verified"),
        ("Pending", "authentic", "pending"),
        ("Rejected", "authentic", "rejected"),
    ]
    excluded_certificates = []
    for title, verdict, review_status in excluded:
        excluded_certificates.append(
            _add_certificate(
                session_factory,
                user_id,
                upload_dir,
                title=title,
                verdict=verdict,
                review_status=review_status,
            )
        )

    public_ids = {
        authentic.public_id,
        self_declared.public_id,
        *(certificate.public_id for certificate in excluded_certificates),
    }
    assert len(public_ids) == 2 + len(excluded_certificates)
    assert all(len(public_id) == 16 for public_id in public_ids)

    slug = client.get("/api/profile/me", headers=_headers(token)).json()["public_slug"]
    counts = client.get("/api/profile/me", headers=_headers(token)).json()
    assert counts["authentic_count"] == 1
    assert counts["self_declared_count"] == 1
    response = client.get(f"/api/public/profiles/{slug}")
    assert response.status_code == 200
    payload = response.json()
    assert payload["full_name"] == "Ada Lovelace"
    assert set(payload) == {"full_name", "member_since", "issuer_verified", "self_declared"}
    assert [item["title"] for item in payload["issuer_verified"]] == ["Issuer Confirmed"]
    assert [item["title"] for item in payload["self_declared"]] == ["Self Declared"]
    assert payload["issuer_verified"][0]["issuer"] == "Credly"
    assert payload["issuer_verified"][0]["verification_url"] == (
        "https://www.credly.com/badges/example/public_url"
    )
    assert payload["issuer_verified"][0]["checked_at"].startswith("2026-12-01")
    assert payload["self_declared"][0]["verdict"] == "unverifiable"
    assert set(payload["issuer_verified"][0]) == {
        "title",
        "organizer",
        "category",
        "issue_date",
        "verdict",
        "checked_at",
        "verification_url",
        "public_id",
        "issuer",
    }

    serialized = response.text
    assert "safe-profile@example.com" not in serialized
    for forbidden in ("user_id", "file_path", "additional_details", "extracted_text"):
        assert forbidden not in serialized
    assert "id" not in payload
    assert "id" not in payload["issuer_verified"][0]
    assert payload["issuer_verified"][0]["public_id"] != str(authentic.id)
    assert payload["self_declared"][0]["public_id"] != str(self_declared.id)
    for title, _, _ in excluded:
        assert title not in serialized

    thumbnail_url = (
        f"/api/public/profiles/{slug}/certificates/{authentic.public_id}/thumbnail"
    )
    thumbnail = client.get(thumbnail_url)
    assert thumbnail.status_code == 200
    assert thumbnail.headers["content-type"] == "image/png"
    assert client.get(
        f"/api/public/profiles/{slug}/certificates/{self_declared.public_id}/thumbnail"
    ).status_code == 200
    assert client.get(
        f"/api/public/profiles/{slug}/certificates/{excluded_certificates[0].public_id}/thumbnail"
    ).status_code == 404


def test_public_profile_omits_non_allowlisted_verification_url(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, session_factory, upload_dir = profile_env
    token = _register_and_login(client, "unsafe-link@example.com")
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "unsafe-link@example.com"))
        assert user is not None
        user_id = user.id
    _add_certificate(
        session_factory,
        user_id,
        upload_dir,
        title="Safe Link Filter",
        verdict="authentic",
        verification_url="https://attacker.example/record",
    )
    slug = client.get("/api/profile/me", headers=_headers(token)).json()["public_slug"]
    response = client.get(f"/api/public/profiles/{slug}")
    assert response.status_code == 200
    assert response.json()["issuer_verified"][0]["verification_url"] is None


def test_qr_decodes_to_profile_url(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    try:
        import zxingcpp
    except ImportError as exc:
        pytest.skip(f"zxing-cpp decoder is unavailable in this environment: {exc}")

    client, _, _ = profile_env
    token = _register_and_login(client, "card-download@example.com", "Ada Byron")
    headers = _headers(token)
    profile = client.get("/api/profile/me", headers=headers).json()

    qr_response = client.get("/api/profile/me/qr.png", headers=headers)
    assert qr_response.status_code == 200
    assert qr_response.headers["content-type"] == "image/png"
    decoded = zxingcpp.read_barcode(Image.open(io.BytesIO(qr_response.content)))
    assert decoded is not None
    assert decoded.text == profile["profile_url"]


def test_card_is_valid_png_with_download_filename(
    profile_env: tuple[TestClient, sessionmaker[Session], Path],
) -> None:
    client, _, _ = profile_env
    token = _register_and_login(client, "card-png@example.com", "Ada Byron")
    headers = _headers(token)
    card_response = client.get("/api/profile/me/card.png", headers=headers)
    assert card_response.status_code == 200
    assert card_response.headers["content-type"] == "image/png"
    assert card_response.headers["content-disposition"] == (
        'attachment; filename="certiflow-card-Ada.png"'
    )
    card = Image.open(io.BytesIO(card_response.content))
    card.verify()
    card = Image.open(io.BytesIO(card_response.content))
    assert card.size == (1200, 700)


def test_init_db_backfills_profile_and_certificate_public_tokens(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'legacy-profile.db').as_posix()}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY,
                        full_name VARCHAR(255) NOT NULL,
                        email VARCHAR(255) NOT NULL,
                        password_hash VARCHAR(255) NOT NULL,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE TABLE certificates (
                        id INTEGER PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        person_name VARCHAR(255) NOT NULL,
                        certificate_title VARCHAR(255) NOT NULL,
                        file_path VARCHAR(500) NOT NULL,
                        verification_status VARCHAR(50) NOT NULL,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
            )
            connection.execute(
                text(
                    """
                    INSERT INTO users (id, full_name, email, password_hash, created_at)
                    VALUES (1, 'Legacy User', 'legacy@example.com', 'hash', '2026-01-01')
                    """
                )
            )
            connection.execute(
                text(
                    """
                    INSERT INTO certificates
                        (id, user_id, person_name, certificate_title, file_path, verification_status, created_at)
                    VALUES
                        (1, 1, 'Legacy User', 'Legacy Certificate', 'old/file.png', 'verified', '2026-01-01')
                    """
                )
            )

        init_db(engine)
        with engine.connect() as connection:
            user = connection.execute(
                text("SELECT public_slug, profile_public FROM users WHERE id = 1")
            ).one()
            certificate = connection.execute(
                text("SELECT public_id FROM certificates WHERE id = 1")
            ).one()
        assert len(user.public_slug) == 12
        assert user.profile_public in (True, 1)
        assert len(certificate.public_id) == 16
    finally:
        engine.dispose()
