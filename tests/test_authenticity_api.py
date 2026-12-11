"""API tests for queued issuer-backed authenticity checks."""

from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate, User
from backend.routes import certificates as certificate_routes
from backend.schemas import ExtractedCertificateFields
from backend.services.authenticity import service as authenticity_service
from backend.services.authenticity.evidence_extractor import CertificateEvidence
from backend.services.authenticity.safe_fetch import FetchHTTPError, FetchResult

_CREDLY_URL = (
    "https://www.credly.com/badges/64a171e7-02d5-4a18-a28a-91ab24983a7b/public_url"
)
_CREDENTIAL_ID = "64a171e7-02d5-4a18-a28a-91ab24983a7b"
_PNG_BYTES = b"\x89PNG\r\n\x1a\n"


@pytest.fixture()
def authenticity_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session], Path, dict[str, str]], None, None]:
    """Provide an isolated API database and deterministic, non-network issuer responses."""
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-authenticity-32bytes")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "60")
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("AUTHENTICITY_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'authenticity-api.db').as_posix()}")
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

    fixture_path = Path(__file__).parent / "fixtures" / "issuers" / "credly" / "valid.html"
    credly_html = fixture_path.read_text(encoding="utf-8")
    fetch_state = {"mode": "valid"}

    def mocked_safe_get(url: str, *, max_bytes: int, timeout: float) -> FetchResult:
        assert url.startswith("https://www.credly.com/")
        assert max_bytes > 0
        assert 0 < timeout <= 10
        if fetch_state["mode"] == "not_found":
            raise FetchHTTPError(
                "Issuer returned HTTP 404.",
                status=404,
                final_url=url,
            )
        return FetchResult(
            final_url=url,
            status=200,
            content_type="text/html",
            text=credly_html,
            bytes=credly_html.encode("utf-8"),
        )

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(certificate_routes, "SessionLocal", test_sessions)
    monkeypatch.setattr(authenticity_service, "safe_get", mocked_safe_get)
    monkeypatch.setattr(
        authenticity_service,
        "extract_evidence",
        lambda path, media_type, ocr: CertificateEvidence(
            media_type=media_type,
            ocr_text=ocr,
            pdf_metadata={"source_file": Path(path).name},
        ),
    )
    try:
        with TestClient(app) as client:
            yield client, test_sessions, upload_dir, fetch_state
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _register_and_login(client: TestClient, full_name: str, email: str) -> str:
    registration = client.post(
        "/api/auth/register",
        json={
            "full_name": full_name,
            "email": email,
            "password": "StrongPassword1!",
        },
    )
    assert registration.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def _create_certificate(
    session_factory: sessionmaker[Session],
    upload_dir: Path,
    email: str,
    *,
    person_name: str = "Ellen Ostrow",
    title: str = "Professional Certified Coach (PCC)",
    credential_id: str | None = _CREDENTIAL_ID,
) -> int:
    file_path = upload_dir / f"{email.split('@')[0]}.png"
    file_path.write_bytes(_PNG_BYTES)
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert user is not None
        certificate = Certificate(
            user_id=user.id,
            person_name=person_name,
            certificate_title=title,
            file_path=str(file_path),
            credential_id=credential_id,
            additional_details={"ocr_text": "Certificate verification evidence"},
        )
        db.add(certificate)
        db.commit()
        db.refresh(certificate)
        return certificate.id


def _verify(
    client: TestClient,
    token: str,
    certificate_id: int,
    body: dict[str, str] | None = None,
):
    return client.post(
        f"/api/certificates/{certificate_id}/authenticity/verify",
        headers={"Authorization": f"Bearer {token}"},
        json=(
            body
            if body is not None
            else {"credential_id": _CREDENTIAL_ID, "verification_url": _CREDLY_URL}
        ),
    )


def test_authenticity_api_returns_authentic_and_history(
    authenticity_env: tuple[TestClient, sessionmaker[Session], Path, dict[str, str]],
) -> None:
    client, session_factory, upload_dir, _ = authenticity_env
    token = _register_and_login(client, "Ellen Ostrow", "ellen@example.com")
    certificate_id = _create_certificate(session_factory, upload_dir, "ellen@example.com")

    queued = _verify(client, token, certificate_id)

    assert queued.status_code == 202
    assert queued.json()["status"] == "queued"
    latest = client.get(
        f"/api/certificates/{certificate_id}/authenticity",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert latest.status_code == 200
    assert latest.json()["status"] == "completed"
    assert latest.json()["verdict"] == "authentic"
    assert latest.json()["method"] == "issuer_page"

    history = client.get(
        f"/api/certificates/{certificate_id}/authenticity/history",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert history.status_code == 200
    assert len(history.json()) == 1


def test_authenticity_api_reports_mismatch_and_official_not_found(
    authenticity_env: tuple[TestClient, sessionmaker[Session], Path, dict[str, str]],
) -> None:
    client, session_factory, upload_dir, fetch_state = authenticity_env
    token = _register_and_login(client, "Ellen Ostrow", "ellen@example.com")
    mismatch_id = _create_certificate(
        session_factory,
        upload_dir,
        "ellen@example.com",
        title="Unrelated Course",
    )

    mismatch = _verify(client, token, mismatch_id)
    mismatch_result = client.get(
        f"/api/certificates/{mismatch_id}/authenticity",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert mismatch.status_code == 202
    assert mismatch_result.json()["verdict"] == "mismatch"

    fetch_state["mode"] = "not_found"
    not_found_id = _create_certificate(
        session_factory,
        upload_dir,
        "ellen@example.com",
    )
    not_found = _verify(client, token, not_found_id)
    not_found_result = client.get(
        f"/api/certificates/{not_found_id}/authenticity",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert not_found.status_code == 202
    assert not_found_result.json()["verdict"] == "likely_fake"


def test_authenticity_api_handles_missing_id_and_lookalike_url(
    authenticity_env: tuple[TestClient, sessionmaker[Session], Path, dict[str, str]],
) -> None:
    client, session_factory, upload_dir, _ = authenticity_env
    token = _register_and_login(client, "Ellen Ostrow", "ellen@example.com")
    certificate_id = _create_certificate(
        session_factory,
        upload_dir,
        "ellen@example.com",
        credential_id=None,
    )

    unverifiable = _verify(client, token, certificate_id, body={})
    result = client.get(
        f"/api/certificates/{certificate_id}/authenticity",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert unverifiable.status_code == 202
    assert result.json()["verdict"] == "unverifiable"

    lookalike = _verify(
        client,
        token,
        certificate_id,
        body={"verification_url": "https://coursera-verify.example.net/ABC123"},
    )
    lookalike_result = client.get(
        f"/api/certificates/{certificate_id}/authenticity",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert lookalike.status_code == 202
    assert lookalike_result.json()["verdict"] == "likely_fake"


def test_authenticity_endpoints_enforce_ownership_and_per_user_rate_limit(
    authenticity_env: tuple[TestClient, sessionmaker[Session], Path, dict[str, str]],
) -> None:
    client, session_factory, upload_dir, _ = authenticity_env
    token_a = _register_and_login(client, "Ellen Ostrow", "ellen@example.com")
    token_b = _register_and_login(client, "Other User", "other@example.com")
    certificate_a = _create_certificate(
        session_factory,
        upload_dir,
        "ellen@example.com",
    )
    certificate_b = _create_certificate(
        session_factory,
        upload_dir,
        "other@example.com",
    )

    assert _verify(client, token_a, certificate_a).status_code == 202
    forbidden = client.get(
        f"/api/certificates/{certificate_a}/authenticity",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert forbidden.status_code == 403

    for _ in range(9):
        assert _verify(client, token_a, certificate_a).status_code == 202
    limited = _verify(client, token_a, certificate_a)
    assert limited.status_code == 429
    other_user_request = _verify(client, token_b, certificate_b)
    assert other_user_request.status_code == 202


def test_supported_issuers_endpoint_is_public(
    authenticity_env: tuple[TestClient, sessionmaker[Session], Path, dict[str, str]],
) -> None:
    client, _, _, _ = authenticity_env

    response = client.get("/api/authenticity/issuers")

    assert response.status_code == 200
    assert any(issuer["key"] == "credly" for issuer in response.json())
    assert all("key" in issuer and "display_name" in issuer for issuer in response.json())


def test_successful_auto_extraction_passes_ocr_to_authenticity_worker(
    authenticity_env: tuple[TestClient, sessionmaker[Session], Path, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, upload_dir, _ = authenticity_env
    _register_and_login(client, "Ellen Ostrow", "ellen@example.com")
    certificate_id = _create_certificate(
        session_factory,
        upload_dir,
        "ellen@example.com",
    )
    captured: list[tuple[int, str | None]] = []
    monkeypatch.setattr("backend.database.SessionLocal", session_factory)
    monkeypatch.setattr(
        certificate_routes,
        "extract_text_from_file",
        lambda _path: SimpleNamespace(text="OCR certificate content"),
    )
    monkeypatch.setattr(
        certificate_routes,
        "extract_certificate_fields_with_groq",
        lambda _text: ExtractedCertificateFields(),
    )
    monkeypatch.setattr(
        certificate_routes,
        "_run_authenticity_check_background",
        lambda cert_id, **kwargs: captured.append((cert_id, kwargs.get("ocr_text"))),
    )

    certificate_routes._extract_single_certificate(certificate_id)

    with session_factory() as db:
        certificate = db.get(Certificate, certificate_id)
        assert certificate is not None
        assert certificate.extraction_status == "completed"
    assert captured == [(certificate_id, "OCR certificate content")]

