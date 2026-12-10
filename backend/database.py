"""SQLite database configuration and SQLAlchemy 2.x session management."""

import os
from collections.abc import Generator
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

load_dotenv()

DEFAULT_DATABASE_URL = "sqlite:///./certiflow.db"
RAW_DATABASE_URL = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL).strip() or DEFAULT_DATABASE_URL


def normalize_database_url(database_url: str) -> str:
    """Normalize postgres:// or postgresql:// URLs for SQLAlchemy psycopg2 driver."""
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg2://" + database_url[len("postgres://") :]
    if database_url.startswith("postgresql://") and "+psycopg" not in database_url:
        return "postgresql+psycopg2://" + database_url[len("postgresql://") :]
    return database_url


DATABASE_URL = normalize_database_url(RAW_DATABASE_URL)
SQL_ECHO = os.getenv("SQL_ECHO", "false").lower() in {"1", "true", "yes"}


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy 2.x ORM models."""


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    """Ensure SQLite enforces foreign key constraints on every connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_db_engine(database_url: str = DATABASE_URL, echo: bool = SQL_ECHO) -> Engine:
    """Create a configured SQLAlchemy engine for the target database URL."""
    normalized_url = normalize_database_url(database_url)
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {
        "echo": echo,
        "future": True,
    }
    if normalized_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    else:
        engine_kwargs["pool_pre_ping"] = True

    db_engine = create_engine(
        normalized_url,
        connect_args=connect_args,
        **engine_kwargs,
    )

    if normalized_url.startswith("sqlite"):
        event.listen(db_engine, "connect", _enable_sqlite_foreign_keys)

    return db_engine


engine = create_db_engine()

SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session and ensure it is closed after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

