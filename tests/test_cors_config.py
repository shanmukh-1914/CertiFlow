"""Unit tests for resolve_cors_origins in backend/main.py."""

import pytest
from fastapi.testclient import TestClient

from backend.main import create_application, resolve_cors_origins


def test_development_cors_defaults(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)

    assert resolve_cors_origins() == ["http://127.0.0.1:5500", "http://localhost:5500"]


def test_development_cors_explicit_origins(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("CORS_ORIGINS", "http://127.0.0.1:3000, http://localhost:3000")

    assert resolve_cors_origins() == ["http://127.0.0.1:3000", "http://localhost:3000"]


def test_production_fails_safely_when_cors_origins_missing_empty_or_wildcard(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")

    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        resolve_cors_origins()

    for invalid_value in ("", "   ", "*", "https://certiflow.vercel.app, *"):
        monkeypatch.setenv("CORS_ORIGINS", invalid_value)
        with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
            resolve_cors_origins()


def test_production_allows_explicit_origins(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("CORS_ORIGINS", "https://certiflow.vercel.app, https://www.certiflow.app")

    assert resolve_cors_origins() == [
        "https://certiflow.vercel.app",
        "https://www.certiflow.app",
    ]


def test_production_allowed_origin_receives_cors_headers(monkeypatch):
    allowed_origin = "https://certiflow.example"
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("CORS_ORIGINS", allowed_origin)

    with TestClient(create_application()) as client:
        response = client.get("/health", headers={"Origin": allowed_origin})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == allowed_origin
