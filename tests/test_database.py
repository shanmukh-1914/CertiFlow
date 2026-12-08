"""Tests for SQLite database initialization, ORM models, relationships, and API health."""

from collections.abc import Generator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine
from backend.init_db import init_db
from backend.main import app
from backend.models import Category, Certificate, User


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    """Create an isolated temporary SQLite database and yield a SQLAlchemy session."""
    db_file = tmp_path / "test_certiflow.db"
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


def test_init_db_creates_expected_tables(tmp_path: Path) -> None:
    """init_db should create users, certificates, and categories tables."""
    db_file = tmp_path / "schema_check.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}", echo=False)
    try:
        init_db(test_engine)
        table_names = set(inspect(test_engine).get_table_names())
        assert {"users", "certificates", "categories"}.issubset(table_names)
    finally:
        test_engine.dispose()


def test_user_and_certificate_relationship(db_session: Session) -> None:
    """User and Certificate should support bidirectional ORM relationships and UTC timestamps."""
    user = User(
        full_name="Ada Lovelace",
        email="ada@example.com",
        password_hash="$2b$12$examplehashedpasswordvalue",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    assert user.id is not None
    assert user.created_at is not None

    cert = Certificate(
        user_id=user.id,
        person_name="Ada Lovelace",
        certificate_title="Analytical Engine Fellowship",
        organizer="Royal Society",
        start_date=date(2026, 1, 10),
        end_date=date(2026, 2, 10),
        duration="1 month",
        category="Computing",
        file_path="backend/uploads/sample_cert.pdf",
        verification_status="pending",
    )
    db_session.add(cert)
    db_session.commit()
    db_session.refresh(cert)
    db_session.refresh(user)

    assert cert.user is user
    assert len(user.certificates) == 1
    assert user.certificates[0].certificate_title == "Analytical Engine Fellowship"
    assert cert.created_at is not None


def test_user_email_unique_constraint(db_session: Session) -> None:
    """Duplicate user emails should violate the unique constraint."""
    db_session.add(
        User(
            full_name="User One",
            email="duplicate@example.com",
            password_hash="hashed_secret_1",
        )
    )
    db_session.commit()

    db_session.add(
        User(
            full_name="User Two",
            email="duplicate@example.com",
            password_hash="hashed_secret_2",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_certificate_foreign_key_and_cascade_delete(db_session: Session) -> None:
    """SQLite should enforce foreign keys and cascade deletes from User to Certificate."""
    orphan_cert = Certificate(
        user_id=99999,
        person_name="Orphan User",
        certificate_title="Invalid FK Certificate",
        file_path="backend/uploads/orphan.pdf",
    )
    db_session.add(orphan_cert)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    user = User(
        full_name="Grace Hopper",
        email="grace@example.com",
        password_hash="hashed_secret_grace",
    )
    cert = Certificate(
        user=user,
        person_name="Grace Hopper",
        certificate_title="Compiler Design Award",
        file_path="backend/uploads/grace_cert.pdf",
    )
    db_session.add(user)
    db_session.commit()

    db_session.delete(user)
    db_session.commit()

    remaining = db_session.scalars(select(Certificate)).all()
    assert remaining == []


def test_category_unique_constraint(db_session: Session) -> None:
    """Category names must be unique."""
    db_session.add(Category(category_name="Cloud Computing"))
    db_session.commit()

    db_session.add(Category(category_name="Cloud Computing"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_existing_fastapi_root_and_health_endpoints() -> None:
    """Existing FastAPI root and health endpoints should remain functional."""
    client = TestClient(app)

    root_response = client.get("/")
    assert root_response.status_code == 200
    assert root_response.json() == {
        "message": "Welcome to CertiFlow API",
        "status": "running",
        "version": "1.0.0",
    }

    health_response = client.get("/health")
    assert health_response.status_code == 200
    assert health_response.json()["status"] == "healthy"
