"""Tests for PostgreSQL DATABASE_URL normalization and engine configuration."""

from unittest.mock import patch

from backend.database import create_db_engine, normalize_database_url


def test_normalize_database_url_handles_postgres_and_sqlite():
    assert (
        normalize_database_url("postgres://user:pass@ep-cool.neon.tech/neondb?sslmode=require")
        == "postgresql+psycopg2://user:pass@ep-cool.neon.tech/neondb?sslmode=require"
    )
    assert (
        normalize_database_url("postgresql://user:pass@ep-cool.neon.tech/neondb?sslmode=require")
        == "postgresql+psycopg2://user:pass@ep-cool.neon.tech/neondb?sslmode=require"
    )
    assert (
        normalize_database_url("postgresql+psycopg2://user:pass@host/db")
        == "postgresql+psycopg2://user:pass@host/db"
    )
    assert normalize_database_url("sqlite:///./certiflow.db") == "sqlite:///./certiflow.db"


def test_create_db_engine_uses_pool_pre_ping_for_postgresql():
    with patch("backend.database.create_engine") as mock_create_engine:
        create_db_engine("postgresql://user:pass@ep-cool.neon.tech/neondb?sslmode=require")

    mock_create_engine.assert_called_once()
    args, kwargs = mock_create_engine.call_args
    assert args[0] == "postgresql+psycopg2://user:pass@ep-cool.neon.tech/neondb?sslmode=require"
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["connect_args"] == {}
