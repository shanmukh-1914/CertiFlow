"""Initialize and safely migrate SQLite database tables for CertiFlow."""

import secrets

from sqlalchemy import Engine, inspect, text

from backend import models  # noqa: F401 - Registers ORM models with Base.metadata
from backend.database import DATABASE_URL, Base, engine


def _apply_safe_migrations(bind_engine: Engine) -> None:
    """Apply additive, non-destructive column migrations to existing tables."""
    inspector = inspect(bind_engine)
    table_names = set(inspector.get_table_names())

    if "users" in table_names:
        user_columns = {column["name"] for column in inspector.get_columns("users")}
        if "token_version" not in user_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE users "
                        "ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"
                    )
                )
        if "public_slug" not in user_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE users ADD COLUMN public_slug VARCHAR(12)")
                )
        if "profile_public" not in user_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE users "
                        "ADD COLUMN profile_public BOOLEAN NOT NULL DEFAULT TRUE"
                    )
                )
        _backfill_unique_tokens(
            bind_engine,
            table="users",
            column="public_slug",
            token_bytes=9,
            index_name="ix_users_public_slug",
        )

    if "certificates" in table_names:
        cert_columns = {column["name"] for column in inspector.get_columns("certificates")}
        if "additional_details" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE certificates ADD COLUMN additional_details JSON")
                )
        if "extraction_status" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE certificates "
                        "ADD COLUMN extraction_status VARCHAR(30) NOT NULL DEFAULT 'queued'"
                    )
                )
        if "extraction_error" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE certificates ADD COLUMN extraction_error TEXT")
                )
        if "custom_display_name" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE certificates ADD COLUMN custom_display_name VARCHAR(150)")
                )
        if "credential_id" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE certificates ADD COLUMN credential_id VARCHAR(255)")
                )
        if "verification_url" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE certificates ADD COLUMN verification_url VARCHAR(1000)")
                )
        if "authenticity_verdict" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE certificates "
                        "ADD COLUMN authenticity_verdict VARCHAR(30) DEFAULT 'not_checked'"
                    )
                )
        if "public_id" not in cert_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE certificates ADD COLUMN public_id VARCHAR(16)")
                )
        _backfill_unique_tokens(
            bind_engine,
            table="certificates",
            column="public_id",
            token_bytes=12,
            index_name="ix_certificates_public_id",
        )

        cert_indexes = {index["name"] for index in inspector.get_indexes("certificates")}
        if "ix_certificates_credential_id" not in cert_indexes:
            with bind_engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE INDEX ix_certificates_credential_id "
                        "ON certificates (credential_id)"
                    )
                )

    if "certificate_authenticity_checks" in table_names:
        check_columns = {
            column["name"]
            for column in inspector.get_columns("certificate_authenticity_checks")
        }
        if "debug_details" not in check_columns:
            with bind_engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE certificate_authenticity_checks "
                        "ADD COLUMN debug_details JSON"
                    )
                )


def _backfill_unique_tokens(
    bind_engine: Engine,
    *,
    table: str,
    column: str,
    token_bytes: int,
    index_name: str,
) -> None:
    """Fill missing or duplicate public tokens before enforcing uniqueness."""
    with bind_engine.begin() as connection:
        rows = connection.execute(
            text(f"SELECT id, {column} FROM {table} ORDER BY id")
        ).all()
        seen: set[str] = set()
        for row_id, value in rows:
            if value and value not in seen:
                seen.add(value)
                continue
            token = secrets.token_urlsafe(token_bytes)
            while token in seen:
                token = secrets.token_urlsafe(token_bytes)
            connection.execute(
                text(f"UPDATE {table} SET {column} = :token WHERE id = :row_id"),
                {"token": token, "row_id": row_id},
            )
            seen.add(token)
        connection.execute(
            text(
                f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} "
                f"ON {table} ({column})"
            )
        )


def init_db(target_engine: Engine | None = None) -> None:
    """Create missing tables and apply safe additive migrations."""
    bind_engine = target_engine or engine
    Base.metadata.create_all(bind=bind_engine)
    _apply_safe_migrations(bind_engine)


if __name__ == "__main__":
    init_db()
    print(f"Database initialized successfully using: {DATABASE_URL}")
