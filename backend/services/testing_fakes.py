"""Environment-gated deterministic service fakes for local end-to-end tests."""

import os


def testing_fake_enabled(name: str) -> bool:
    """Enable a testing fake only outside production."""
    app_env = os.getenv("APP_ENV", "").strip().casefold()
    environment = os.getenv("ENVIRONMENT", "").strip().casefold()
    value = os.getenv(name, "").strip().casefold()
    return (
        app_env != "production"
        and environment != "production"
        and value in {"1", "true", "yes", "on"}
    )
