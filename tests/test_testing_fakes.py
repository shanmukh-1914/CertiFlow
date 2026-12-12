"""Safety checks for environment-gated local service fakes."""

import pytest

from backend.services.testing_fakes import testing_fake_enabled as is_testing_fake_enabled


@pytest.mark.parametrize("flag", ["TESTING_FAKE_AI", "TESTING_FAKE_EMAIL"])
def test_testing_fakes_are_never_enabled_in_production(
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(flag, "true")

    assert is_testing_fake_enabled(flag) is False


def test_testing_fakes_respect_production_environment_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("TESTING_FAKE_AI", "true")

    assert is_testing_fake_enabled("TESTING_FAKE_AI") is False


def test_testing_fake_requires_explicit_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("TESTING_FAKE_AI", raising=False)

    assert is_testing_fake_enabled("TESTING_FAKE_AI") is False
