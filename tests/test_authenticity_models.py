from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine
from backend.init_db import init_db
from backend.models import Certificate, CertificateAuthenticityCheck, User
from backend.schemas import (
    AuthenticityVerifyRequest,
    CertificateAuthenticityResponse,
)


def test_safe_migrations_add_authenticity_columns_to_existing_database(tmp_path: Path) -> None:
    """Existing certificate tables receive the new columns and credential index additively."""
    db_file = tmp_path / "existing_certiflow.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}", echo=False)
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE users ("
                    "id INTEGER PRIMARY KEY, "
                    "full_name VARCHAR(255) NOT NULL, "
                    "email VARCHAR(255) NOT NULL, "
                    "password_hash VARCHAR(255) NOT NULL, "
                    "created_at DATETIME NOT NULL)"
                )
            )
            connection.execute(
                text(
                    "CREATE TABLE certificates ("
                    "id INTEGER PRIMARY KEY, "
                    "user_id INTEGER NOT NULL, "
                    "person_name VARCHAR(255) NOT NULL, "
                    "certificate_title VARCHAR(255) NOT NULL, "
                    "organizer VARCHAR(255), "
                    "start_date DATE, "
                    "end_date DATE, "
                    "duration VARCHAR(100), "
                    "category VARCHAR(100), "
                    "additional_details JSON, "
                    "file_path VARCHAR(500) NOT NULL, "
                    "verification_status VARCHAR(50) NOT NULL DEFAULT 'pending', "
                    "created_at DATETIME NOT NULL)"
                )
            )

        init_db(test_engine)

        inspector = inspect(test_engine)
        certificate_columns = {
            column["name"]: column for column in inspector.get_columns("certificates")
        }
        assert {
            "credential_id",
            "verification_url",
            "authenticity_verdict",
        }.issubset(certificate_columns)
        assert certificate_columns["authenticity_verdict"]["default"] == "'not_checked'"
        assert "ix_certificates_credential_id" in {
            index["name"] for index in inspector.get_indexes("certificates")
        }
        assert "certificate_authenticity_checks" in inspector.get_table_names()
        assert "debug_details" in {
            column["name"]
            for column in inspector.get_columns("certificate_authenticity_checks")
        }

        init_db(test_engine)
    finally:
        test_engine.dispose()


def test_safe_migration_adds_debug_details_to_existing_check_table(tmp_path: Path) -> None:
    test_engine = create_db_engine(
        f"sqlite:///{(tmp_path / 'old_authenticity_checks.db').as_posix()}",
        echo=False,
    )
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    "CREATE TABLE certificate_authenticity_checks ("
                    "id INTEGER PRIMARY KEY, "
                    "certificate_id INTEGER NOT NULL, "
                    "verdict VARCHAR(30) NOT NULL, "
                    "confidence FLOAT NOT NULL, "
                    "method VARCHAR(50) NOT NULL, "
                    "issuer_key VARCHAR(50), "
                    "credential_id VARCHAR(255), "
                    "verification_url VARCHAR(1000), "
                    "issuer_record JSON, "
                    "field_comparison JSON, "
                    "signals JSON, "
                    "summary TEXT NOT NULL, "
                    "status VARCHAR(20) NOT NULL, "
                    "error TEXT, "
                    "checked_at DATETIME NOT NULL)"
                )
            )

        init_db(test_engine)

        assert "debug_details" in {
            column["name"]
            for column in inspect(test_engine).get_columns(
                "certificate_authenticity_checks"
            )
        }
    finally:
        test_engine.dispose()


def test_certificate_delete_cascades_to_authenticity_checks(tmp_path: Path) -> None:
    """Deleting a certificate removes its persisted authenticity checks."""
    db_file = tmp_path / "authenticity_cascade.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}", echo=False)
    init_db(test_engine)
    testing_session_local = sessionmaker(
        bind=test_engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    try:
        with testing_session_local() as session:
            user = User(
                full_name="Ada Lovelace",
                email="authenticity-cascade@example.com",
                password_hash="hashed-password",
            )
            certificate = Certificate(
                user=user,
                person_name="Ada Lovelace",
                certificate_title="Analytical Engine Award",
                file_path="uploads/analytical-engine.pdf",
            )
            certificate.authenticity_checks.extend(
                [
                    CertificateAuthenticityCheck(
                        verdict="unverifiable",
                        confidence=0.0,
                        method="none",
                        summary="Older check.",
                        status="completed",
                        checked_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                    ),
                    CertificateAuthenticityCheck(
                        verdict="authentic",
                        confidence=0.98,
                        method="issuer_api",
                        summary="Newer check.",
                        status="completed",
                        checked_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
                    ),
                ]
            )
            session.add(user)
            session.commit()
            certificate_id = certificate.id

            session.expire(certificate, ["authenticity_checks"])
            assert [
                check.summary for check in certificate.authenticity_checks
            ] == ["Newer check.", "Older check."]

            session.execute(
                delete(Certificate).where(Certificate.id == certificate_id)
            )
            session.commit()

            assert session.query(CertificateAuthenticityCheck).count() == 0
    finally:
        test_engine.dispose()


def test_authenticity_schemas_serialize_nested_evidence() -> None:
    """Request values are normalized and ORM authenticity evidence serializes as JSON."""
    request = AuthenticityVerifyRequest(
        credential_id="  CRD-123  ",
        verification_url="https://verify.example.org/credentials/CRD-123",
    )
    assert request.credential_id == "CRD-123"
    assert str(request.verification_url) == "https://verify.example.org/credentials/CRD-123"

    check = CertificateAuthenticityCheck(
        id=1,
        certificate_id=42,
        verdict="authentic",
        confidence=0.98,
        method="issuer_api",
        issuer_key="example_issuer",
        credential_id="CRD-123",
        verification_url="https://verify.example.org/credentials/CRD-123",
        issuer_record={"recipient_name": "Ada Lovelace"},
        field_comparison={
            "person_name": {
                "certificate_value": "Ada Lovelace",
                "issuer_value": "Ada Lovelace",
                "match_level": "exact",
                "score": 1.0,
            }
        },
        debug_details={
            "adapter": "credly",
            "fetches": [{"requested_url": "https://www.credly.com/badges/123", "http_status": 200}],
        },
        signals=[
            {
                "code": "issuer_record_match",
                "severity": "info",
                "message": "The issuer record matched the certificate.",
            }
        ],
        summary="The issuer record matches the certificate details.",
        status="completed",
        checked_at=datetime(2026, 12, 11, tzinfo=timezone.utc),
    )
    response = CertificateAuthenticityResponse.model_validate(check)
    serialized = response.model_dump(mode="json")

    assert serialized["verdict"] == "authentic"
    assert serialized["field_comparison"]["person_name"]["score"] == 1.0
    assert serialized["debug_details"]["fetches"][0]["http_status"] == 200
    assert serialized["signals"][0]["severity"] == "info"
    assert serialized["checked_at"] == "2026-12-11T00:00:00Z"
