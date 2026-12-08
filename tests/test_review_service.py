"""Unit tests for Phase 9 Step 1: CertificateReviewRequest schema and review_owned_certificate service."""

from collections.abc import Generator
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine
from backend.init_db import init_db
from backend.models import Certificate, User
from backend.schemas import CertificateReviewRequest
from backend.services import certificate_service
from backend.services.certificate_service import review_owned_certificate, to_certificate_response


@pytest.fixture()
def db_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Session, None, None]:
    """Create an isolated temporary SQLite session for service tests."""
    monkeypatch.setattr(certificate_service, "upsert_certificate_embedding", lambda *_a, **_kw: None)
    monkeypatch.setattr(certificate_service, "delete_certificate_embedding", lambda *_a, **_kw: None)
    db_file = tmp_path / "test_review_service.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}", echo=False)
    init_db(test_engine)

    testing_session_local = sessionmaker(
        bind=test_engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    session = testing_session_local()
    try:
        yield session
    finally:
        session.close()
        test_engine.dispose()


def test_review_request_normalizes_empty_fields_and_validates_status() -> None:
    """Empty optional strings/dates normalize to None; invalid status or blank required fields fail."""
    req = CertificateReviewRequest(
        person_name="  Ada Lovelace  ",
        certificate_title="  AI Systems Workshop  ",
        organizer="   ",
        start_date="",
        end_date="",
        duration="",
        category="",
        verification_status="VERIFIED",
    )
    assert req.person_name == "Ada Lovelace"
    assert req.certificate_title == "AI Systems Workshop"
    assert req.organizer is None
    assert req.start_date is None
    assert req.end_date is None
    assert req.duration is None
    assert req.category is None
    assert req.verification_status == "verified"

    with pytest.raises(ValidationError):
        CertificateReviewRequest(
            person_name="   ",
            certificate_title="Valid Title",
            verification_status="verified",
        )

    with pytest.raises(ValidationError):
        CertificateReviewRequest(
            person_name="Ada",
            certificate_title="Valid Title",
            verification_status="pending",
        )


def test_review_request_rejects_end_date_before_start_date() -> None:
    """end_date earlier than start_date must fail validation."""
    with pytest.raises(ValidationError, match="end_date cannot be earlier than start_date"):
        CertificateReviewRequest(
            person_name="Ada Lovelace",
            certificate_title="Workshop",
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 1),
            verification_status="verified",
        )


def test_review_owned_certificate_updates_metadata_and_enforces_ownership(
    db_session: Session,
) -> None:
    """review_owned_certificate atomically updates metadata/status and blocks non-owners."""
    owner = User(full_name="Alice", email="alice@example.com", password_hash="hash_a")
    other = User(full_name="Bob", email="bob@example.com", password_hash="hash_b")
    db_session.add_all([owner, other])
    db_session.commit()
    db_session.refresh(owner)
    db_session.refresh(other)

    cert = Certificate(
        user_id=owner.id,
        person_name="Alice",
        certificate_title="initial.pdf",
        file_path="backend/uploads/initial.pdf",
        verification_status="pending",
    )
    db_session.add(cert)
    db_session.commit()
    db_session.refresh(cert)

    review_payload = CertificateReviewRequest(
        person_name="Alice M.",
        certificate_title="Cloud Architecture Workshop",
        organizer="Tech Institute",
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 5),
        duration="5 days",
        category="workshop",
        verification_status="verified",
    )

    with pytest.raises(HTTPException) as exc_info:
        review_owned_certificate(db_session, other, cert.id, review_payload)
    assert exc_info.value.status_code == 403

    updated = review_owned_certificate(db_session, owner, cert.id, review_payload)
    response = to_certificate_response(updated)
    assert response.person_name == "Alice M."
    assert response.certificate_title == "Cloud Architecture Workshop"
    assert response.organizer == "Tech Institute"
    assert response.start_date == date(2026, 3, 1)
    assert response.end_date == date(2026, 3, 5)
    assert response.duration == "5 days"
    assert response.category == "Workshop"
    assert response.verification_status == "verified"

