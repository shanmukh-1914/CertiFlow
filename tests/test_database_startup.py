"""Tests for idempotent database table creation on startup."""

from sqlalchemy import create_engine, inspect

import backend.models  # noqa: F401
from backend.database import Base


def test_create_all_creates_users_and_certificates_tables(tmp_path):
    db_path = tmp_path / "fresh_prod.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    try:
        Base.metadata.create_all(bind=engine)
        tables = set(inspect(engine).get_table_names())
        assert "users" in tables
        assert "certificates" in tables

        # Idempotent second call must succeed without error
        Base.metadata.create_all(bind=engine)
    finally:
        engine.dispose()
