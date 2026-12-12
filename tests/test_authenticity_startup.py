from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend import database
from backend.database import create_db_engine
from backend.init_db import init_db
from backend.main import create_application
from backend.models import Certificate, CertificateAuthenticityCheck, User, utc_now


@pytest.fixture()
def startup_sessions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[sessionmaker[Session]]:
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'startup.db').as_posix()}")
    init_db(engine)
    test_sessions = sessionmaker(
        bind=engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(database, "SessionLocal", test_sessions)
    try:
        yield test_sessions
    finally:
        engine.dispose()


@pytest.mark.parametrize("stuck_status", ["queued", "running"])
def test_startup_marks_interrupted_authenticity_checks_failed_and_syncs_badge(
    startup_sessions: sessionmaker[Session],
    stuck_status: str,
) -> None:
    with startup_sessions() as db:
        user = User(
            full_name="Ada Lovelace",
            email=f"{stuck_status}@example.com",
            password_hash="test-hash",
        )
        db.add(user)
        db.flush()
        certificate = Certificate(
            user_id=user.id,
            person_name="Ada Lovelace",
            certificate_title="Analytical Engine",
            file_path="uploads/certificate.pdf",
            authenticity_verdict="authentic",
        )
        db.add(certificate)
        db.flush()
        check = CertificateAuthenticityCheck(
            certificate_id=certificate.id,
            verdict="unverifiable",
            confidence=0.2,
            method="none",
            summary="Check interrupted before restart.",
            status=stuck_status,
            checked_at=utc_now() - timedelta(minutes=6),
        )
        db.add(check)
        db.commit()
        certificate_id = certificate.id
        check_id = check.id

    with TestClient(create_application()) as client:
        assert client.get("/health").status_code == 200

    with startup_sessions() as db:
        check = db.get(CertificateAuthenticityCheck, check_id)
        certificate = db.get(Certificate, certificate_id)
        assert check is not None
        assert certificate is not None
        assert check.status == "failed"
        assert check.verdict == "error"
        assert check.error
        assert certificate.authenticity_verdict == check.verdict


def test_startup_preserves_completed_checks_and_repairs_badge_consistency(
    startup_sessions: sessionmaker[Session],
) -> None:
    with startup_sessions() as db:
        user = User(
            full_name="Grace Hopper",
            email="completed-check@example.com",
            password_hash="test-hash",
        )
        db.add(user)
        db.flush()
        certificate = Certificate(
            user_id=user.id,
            person_name="Grace Hopper",
            certificate_title="Compiler Design",
            file_path="uploads/compiler.pdf",
            authenticity_verdict="authentic",
        )
        db.add(certificate)
        db.flush()
        check = CertificateAuthenticityCheck(
            certificate_id=certificate.id,
            verdict="mismatch",
            confidence=0.9,
            method="issuer_page",
            summary="Issuer data did not match.",
            status="completed",
            checked_at=utc_now(),
        )
        db.add(check)
        db.commit()
        certificate_id = certificate.id
        check_id = check.id

    with TestClient(create_application()) as client:
        assert client.get("/health").status_code == 200

    with startup_sessions() as db:
        check = db.get(CertificateAuthenticityCheck, check_id)
        certificate = db.get(Certificate, certificate_id)
        assert check is not None
        assert certificate is not None
        assert check.status == "completed"
        assert certificate.authenticity_verdict == check.verdict == "mismatch"


def test_startup_preserves_active_checks_younger_than_five_minutes(
    startup_sessions: sessionmaker[Session],
) -> None:
    with startup_sessions() as db:
        user = User(
            full_name="Katherine Johnson",
            email="recent-check@example.com",
            password_hash="test-hash",
        )
        db.add(user)
        db.flush()
        certificate = Certificate(
            user_id=user.id,
            person_name="Katherine Johnson",
            certificate_title="Orbital Mechanics",
            file_path="uploads/orbital.pdf",
        )
        db.add(certificate)
        db.flush()
        check = CertificateAuthenticityCheck(
            certificate_id=certificate.id,
            verdict="unverifiable",
            confidence=0.2,
            method="none",
            summary="Check is still in progress.",
            status="running",
            checked_at=utc_now() - timedelta(minutes=4),
        )
        db.add(check)
        db.commit()
        certificate_id = certificate.id
        check_id = check.id

    with TestClient(create_application()) as client:
        assert client.get("/health").status_code == 200

    with startup_sessions() as db:
        check = db.get(CertificateAuthenticityCheck, check_id)
        certificate = db.get(Certificate, certificate_id)
        assert check is not None
        assert certificate is not None
        assert check.status == "running"
        assert certificate.authenticity_verdict == "running"
