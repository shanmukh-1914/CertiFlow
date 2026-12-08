"""API tests for Phase 11 Step 4: POST /api/certificates/semantic-search and /reindex."""

from collections.abc import Generator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate, User
from backend.services import certificate_service
from backend.services.vector_service import VectorDatabaseError


@pytest.fixture()
def semantic_api_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    """Provide an isolated SQLite DB and TestClient for semantic search API tests."""
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-semantic-32b")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")

    db_file = tmp_path / "test_semantic_api.db"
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


def _create_user_and_token(client: TestClient, full_name: str, email: str) -> tuple[int, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login.status_code == 200
    return user_id, login.json()["access_token"]


def test_semantic_search_requires_authentication(
    semantic_api_env: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Unauthenticated requests to /semantic-search and /reindex must return 401."""
    client, _ = semantic_api_env
    assert client.post("/api/certificates/semantic-search", json={"query": "python"}).status_code == 401
    assert client.post("/api/certificates/reindex").status_code == 401


def test_semantic_search_validation_errors(
    semantic_api_env: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Blank query, >500 char query, and out-of-range limit must return 422."""
    client, _ = semantic_api_env
    _, token = _create_user_and_token(client, "Ada", "ada@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    assert client.post("/api/certificates/semantic-search", headers=headers, json={"query": "   "}).status_code == 422
    assert client.post("/api/certificates/semantic-search", headers=headers, json={"query": "a" * 501}).status_code == 422
    assert client.post("/api/certificates/semantic-search", headers=headers, json={"query": "python", "limit": 0}).status_code == 422
    assert client.post("/api/certificates/semantic-search", headers=headers, json={"query": "python", "limit": 21}).status_code == 422


def test_semantic_search_success_and_strict_ownership_filtering(
    semantic_api_env: tuple[TestClient, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Search returns only current user's verified certs, even if vector store returns extra IDs."""
    client, session_factory = semantic_api_env
    user_a_id, token_a = _create_user_and_token(client, "Alice", "alice@example.com")
    user_b_id, _ = _create_user_and_token(client, "Bob", "bob@example.com")

    with session_factory() as db:
        cert_a_verified = Certificate(
            user_id=user_a_id,
            person_name="Alice",
            certificate_title="Applied Python & ML",
            organizer="Google",
            category="Workshop",
            duration="5 days",
            start_date=date(2026, 2, 1),
            end_date=date(2026, 2, 5),
            file_path="backend/uploads/secret_a1.pdf",
            verification_status="verified",
        )
        cert_a_pending = Certificate(
            user_id=user_a_id,
            person_name="Alice",
            certificate_title="Pending Python Cert",
            file_path="backend/uploads/secret_a2.pdf",
            verification_status="pending",
        )
        cert_b_verified = Certificate(
            user_id=user_b_id,
            person_name="Bob",
            certificate_title="Bob's Python Cert",
            file_path="backend/uploads/secret_b1.pdf",
            verification_status="verified",
        )
        db.add_all([cert_a_verified, cert_a_pending, cert_b_verified])
        db.commit()
        db.refresh(cert_a_verified)
        db.refresh(cert_a_pending)
        db.refresh(cert_b_verified)
        id_a_ver = cert_a_verified.id
        id_a_pend = cert_a_pending.id
        id_b_ver = cert_b_verified.id

    # Mock vector service returning Alice's verified cert, Alice's pending cert, AND Bob's cert
    def fake_search(user_id: int, query: str, limit: int = 10, **_kwargs):
        assert user_id == user_a_id
        assert query == "Show my Python certificates"
        assert limit == 5
        return [
            {"certificate_id": id_b_ver, "score": 0.99},
            {"certificate_id": id_a_pend, "score": 0.95},
            {"certificate_id": id_a_ver, "score": 0.91},
        ]

    monkeypatch.setattr(certificate_service, "search_user_certificates", fake_search)

    res = client.post(
        "/api/certificates/semantic-search",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"query": "  Show my Python certificates  ", "limit": 5},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["query"] == "Show my Python certificates"
    assert body["total_results"] == 1
    assert len(body["results"]) == 1
    item = body["results"][0]
    assert item["certificate_id"] == id_a_ver
    assert item["certificate_title"] == "Applied Python & ML"
    assert item["organizer"] == "Google"
    assert item["similarity_score"] == 0.91
    assert "file_path" not in item


def test_semantic_search_empty_results_and_vector_error_503(
    semantic_api_env: tuple[TestClient, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty matches return 200 with []; VectorServiceError returns HTTP 503."""
    client, _ = semantic_api_env
    _, token = _create_user_and_token(client, "Ada", "ada@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    monkeypatch.setattr(certificate_service, "search_user_certificates", lambda **_kw: [])
    empty_res = client.post(
        "/api/certificates/semantic-search",
        headers=headers,
        json={"query": "quantum computing"},
    )
    assert empty_res.status_code == 200
    assert empty_res.json() == {"query": "quantum computing", "total_results": 0, "results": []}

    def fail_search(**_kw):
        raise VectorDatabaseError("ChromaDB offline")

    monkeypatch.setattr(certificate_service, "search_user_certificates", fail_search)
    err_res = client.post(
        "/api/certificates/semantic-search",
        headers=headers,
        json={"query": "python"},
    )
    assert err_res.status_code == 503


def test_reindex_endpoint_indexes_only_current_users_verified_certificates(
    semantic_api_env: tuple[TestClient, sessionmaker[Session]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/certificates/reindex indexes only the authenticated user's verified certs."""
    client, session_factory = semantic_api_env
    user_a_id, token_a = _create_user_and_token(client, "Alice", "alice@example.com")
    user_b_id, _ = _create_user_and_token(client, "Bob", "bob@example.com")

    with session_factory() as db:
        db.add_all(
            [
                Certificate(
                    user_id=user_a_id,
                    person_name="Alice",
                    certificate_title="Alice Verified",
                    file_path="backend/uploads/a1.pdf",
                    verification_status="verified",
                ),
                Certificate(
                    user_id=user_a_id,
                    person_name="Alice",
                    certificate_title="Alice Pending",
                    file_path="backend/uploads/a2.pdf",
                    verification_status="pending",
                ),
                Certificate(
                    user_id=user_b_id,
                    person_name="Bob",
                    certificate_title="Bob Verified",
                    file_path="backend/uploads/b1.pdf",
                    verification_status="verified",
                ),
            ]
        )
        db.commit()

    indexed_titles: list[str] = []
    monkeypatch.setattr(
        certificate_service,
        "upsert_certificate_embedding",
        lambda cert, **_kw: indexed_titles.append(cert.certificate_title),
    )

    res = client.post(
        "/api/certificates/reindex",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert res.status_code == 200
    assert res.json()["indexed_count"] == 1
    assert indexed_titles == ["Alice Verified"]

    def fail_upsert(*_a, **_kw):
        raise VectorDatabaseError("ChromaDB error")

    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", fail_upsert)
    err_res = client.post(
        "/api/certificates/reindex",
        headers={"Authorization": f"Bearer {token_a}"},
    )
    assert err_res.status_code == 503



def test_semantic_search_returns_similarity_and_ranking_scores():
    from backend.schemas import SemanticSearchResult

    item = SemanticSearchResult(
        certificate_id=106,
        certificate_title="CERTIFICATE OF APPRECIATION",
        person_name="Elena Rodriguez",
        organizer="Org",
        category="Achievement",
        duration=None,
        start_date=None,
        end_date=None,
        verification_status="verified",
        similarity_score=0.42,
        ranking_score=0.57,
    )
    dumped = item.model_dump()
    assert dumped["similarity_score"] == 0.42
    assert dumped["ranking_score"] == 0.57
    assert 0.0 <= dumped["ranking_score"] <= 1.0
