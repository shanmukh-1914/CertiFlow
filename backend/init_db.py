"""Initialize and safely migrate SQLite database tables for CertiFlow."""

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

        cert_indexes = {index["name"] for index in inspector.get_indexes("certificates")}
        if "ix_certificates_credential_id" not in cert_indexes:
            with bind_engine.begin() as connection:
                connection.execute(
                    text(
                        "CREATE INDEX ix_certificates_credential_id "
                        "ON certificates (credential_id)"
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
