"""Focused tests for Phase 11 Step 3: certificate lifecycle integration with ChromaDB."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate, User
from backend.services import certificate_service
from backend.services.certificate_service import reindex_verified_certificates
from backend.services.vector_service import VectorDatabaseError

VALID_PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


@pytest.fixture()
def lifecycle_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[
    tuple[TestClient, sessionmaker[Session], list[tuple[str, int]], set[int], Path],
    None,
    None,
]:
    """Provide isolated DB, upload dir, TestClient, and mocked vector-service call log."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-lifecycle-32b")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))

    vector_calls: list[tuple[str, int]] = []
    vector_entries: set[int] = set()

    def fake_upsert(cert: Certificate, **_kwargs) -> None:
        vector_calls.append(("upsert", cert.id))
        vector_entries.add(cert.id)

    def fake_delete(cert_id: int, **_kwargs) -> None:
        vector_calls.append(("delete", cert_id))
        vector_entries.discard(cert_id)

    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", fake_upsert)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", fake_delete)

    db_file = tmp_path / "test_lifecycle.db"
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
            yield client, testing_session_local, vector_calls, vector_entries, upload_dir
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def _create_user_and_upload(client: TestClient, email: str = "ada@example.com") -> tuple[str, int]:
    client.post(
        "/api/auth/register",
        json={"full_name": "Ada Lovelace", "email": email, "password": "StrongPassword1!"},
    )
    token = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    ).json()["access_token"]

    up_res = client.post(
        "/api/certificates/upload",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", ("cert.pdf", VALID_PDF_BYTES, "application/pdf"))],
    )
    assert up_res.status_code == 201
    return token, up_res.json()["certificates"][0]["id"]


def test_upload_pending_does_not_index_and_approve_reject_delete_sync_vector(
    lifecycle_env: tuple[
        TestClient, sessionmaker[Session], list[tuple[str, int]], set[int], Path
    ],
) -> None:
    """Pending uploads are not indexed; approve upserts; reject and delete remove from vector DB."""
    client, session_factory, vector_calls, vector_entries, _upload_dir = lifecycle_env
    token, cert_id = _create_user_and_upload(client)
    headers = {"Authorization": f"Bearer {token}"}

    # Pending upload must not trigger vector upsert
    assert vector_calls == []

    # Approve -> triggers upsert
    approve_res = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada Lovelace",
            "certificate_title": "Python Workshop",
            "verification_status": "verified",
        },
    )
    assert approve_res.status_code == 200
    assert vector_calls == [("upsert", cert_id)]
    assert cert_id in vector_entries

    # Reject -> triggers delete
    reject_res = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada Lovelace",
            "certificate_title": "Python Workshop",
            "verification_status": "rejected",
        },
    )
    assert reject_res.status_code == 200
    assert vector_calls == [("upsert", cert_id), ("delete", cert_id)]
    assert cert_id not in vector_entries

    # Delete -> triggers delete
    with session_factory() as db:
        certificate = db.get(Certificate, cert_id)
        assert certificate is not None
        stored_file = Path(certificate.file_path)
        assert stored_file.is_file()

    del_res = client.delete(f"/api/certificates/{cert_id}", headers=headers)
    assert del_res.status_code == 200
    assert vector_calls == [("upsert", cert_id), ("delete", cert_id), ("delete", cert_id)]
    assert not stored_file.exists()
    assert cert_id not in vector_entries
    with session_factory() as db:
        assert db.get(Certificate, cert_id) is None


def test_vector_error_rolls_back_sqlite_on_review_and_delete(
    lifecycle_env: tuple[
        TestClient, sessionmaker[Session], list[tuple[str, int]], set[int], Path
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If ChromaDB fails during review, SQLite still commits; delete still rolls back and returns 503."""
    client, session_factory, *_ = lifecycle_env
    token, cert_id = _create_user_and_upload(client)
    headers = {"Authorization": f"Bearer {token}"}

    def fail_vector(*_args, **_kwargs) -> None:
        raise VectorDatabaseError("Chroma unavailable")

    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", fail_vector)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", fail_vector)

    review_res = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada Lovelace",
            "certificate_title": "Updated Title",
            "verification_status": "verified",
        },
    )
    assert review_res.status_code == 200
    assert review_res.json()["verification_status"] == "verified"

    with session_factory() as db:
        cert = db.get(Certificate, cert_id)
        assert cert is not None
        assert cert.verification_status == "verified"
        assert cert.certificate_title == "Updated Title"

    reject_res = client.put(
        f"/api/certificates/{cert_id}/review",
        headers=headers,
        json={
            "person_name": "Ada Lovelace",
            "certificate_title": "Updated Title",
            "verification_status": "rejected",
        },
    )
    assert reject_res.status_code == 200
    assert reject_res.json()["verification_status"] == "rejected"

    with session_factory() as db:
        cert = db.get(Certificate, cert_id)
        assert cert is not None
        assert cert.verification_status == "rejected"

    del_res = client.delete(f"/api/certificates/{cert_id}", headers=headers)
    assert del_res.status_code == 503

    with session_factory() as db:
        assert db.get(Certificate, cert_id) is not None


def test_reindex_verified_certificates_indexes_only_verified(
    lifecycle_env: tuple[
        TestClient, sessionmaker[Session], list[tuple[str, int]], set[int], Path
    ],
) -> None:
    """reindex_verified_certificates should index only verified rows."""
    _, session_factory, vector_calls, vector_entries, _upload_dir = lifecycle_env

    with session_factory() as db:
        user = User(full_name="Ada", email="reindex@example.com", password_hash="hash")
        db.add(user)
        db.commit()
        db.refresh(user)

        c1 = Certificate(
            user_id=user.id,
            person_name="Ada",
            certificate_title="Verified 1",
            file_path="backend/uploads/1.pdf",
            verification_status="verified",
        )
        c2 = Certificate(
            user_id=user.id,
            person_name="Ada",
            certificate_title="Pending 2",
            file_path="backend/uploads/2.pdf",
            verification_status="pending",
        )
        c3 = Certificate(
            user_id=user.id,
            person_name="Ada",
            certificate_title="Rejected 3",
            file_path="backend/uploads/3.pdf",
            verification_status="rejected",
        )
        db.add_all([c1, c2, c3])
        db.commit()
        db.refresh(c1)

        result = reindex_verified_certificates(db, user_id=user.id)
        assert result == {"indexed_count": 1}
        assert vector_calls == [("upsert", c1.id)]
        assert vector_entries == {c1.id}

