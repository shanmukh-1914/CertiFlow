"""Tests verifying certificate review commits even when vector indexing fails."""

from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.database import Base
from backend.models import Certificate, User
from backend.schemas import CertificateReviewRequest
from backend.services.certificate_service import review_owned_certificate
from backend.services.vector_service import VectorServiceError


def _setup_db_and_cert(tmp_path):
    db_path = tmp_path / "review_resilience.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()

    user = User(
        full_name="Reviewer",
        email="reviewer@example.com",
        password_hash="hashed_password_placeholder",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    cert = Certificate(
        user_id=user.id,
        person_name="Reviewer",
        certificate_title="Python Workshop",
        file_path="uploads/cert.pdf",
        verification_status="pending",
    )
    db.add(cert)
    db.commit()
    db.refresh(cert)
    return engine, db, user, cert


def test_approval_commits_when_upsert_embedding_fails(tmp_path):
    engine, db, user, cert = _setup_db_and_cert(tmp_path)
    try:
        payload = CertificateReviewRequest(
            person_name="Reviewer",
            certificate_title="Python Workshop",
            organizer="CertiFlow Academy",
            verification_status="verified",
        )
        with patch(
            "backend.services.certificate_service.upsert_certificate_embedding",
            side_effect=VectorServiceError("ChromaDB unavailable"),
        ):
            updated = review_owned_certificate(
                db=db,
                current_user=user,
                certificate_id=cert.id,
                review_data=payload,
            )

        assert updated.verification_status == "verified"
        db.expire_all()
        persisted = db.get(Certificate, cert.id)
        assert persisted is not None
        assert persisted.verification_status == "verified"
    finally:
        db.close()
        engine.dispose()


def test_rejection_commits_when_delete_embedding_fails(tmp_path):
    engine, db, user, cert = _setup_db_and_cert(tmp_path)
    try:
        payload = CertificateReviewRequest(
            person_name="Reviewer",
            certificate_title="Python Workshop",
            organizer="CertiFlow Academy",
            verification_status="rejected",
        )
        with patch(
            "backend.services.certificate_service.delete_certificate_embedding",
            side_effect=VectorServiceError("ChromaDB unavailable"),
        ):
            updated = review_owned_certificate(
                db=db,
                current_user=user,
                certificate_id=cert.id,
                review_data=payload,
            )

        assert updated.verification_status == "rejected"
        db.expire_all()
        persisted = db.get(Certificate, cert.id)
        assert persisted is not None
        assert persisted.verification_status == "rejected"
    finally:
        db.close()
        engine.dispose()
