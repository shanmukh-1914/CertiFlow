"""Focused unit tests for application-level rate limiting."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.services.rate_limit_service import rate_limit, reset_rate_limits


def _make_request(client_ip: str = "192.0.2.10", headers: dict[str, str] | None = None):
    return SimpleNamespace(
        client=SimpleNamespace(host=client_ip),
        headers=headers or {},
    )


def test_rate_limit_enforces_max_requests_and_returns_429():
    reset_rate_limits()
    dep = rate_limit("auth_login_test", max_requests=5, window_seconds=60)
    req = _make_request("198.51.100.1")

    for _ in range(5):
        dep(req)

    with pytest.raises(HTTPException) as exc_info:
        dep(req)

    assert exc_info.value.status_code == 429
    assert "Too many requests" in exc_info.value.detail
    assert int(exc_info.value.headers["Retry-After"]) >= 1


def test_rate_limit_isolates_clients_and_ignores_spoofed_forwarded_for_by_default(monkeypatch):
    reset_rate_limits()
    monkeypatch.delenv("TRUST_PROXY_HEADERS", raising=False)
    dep = rate_limit("auth_forgot_test", max_requests=3, window_seconds=900)

    # Spoofed X-Forwarded-For should be ignored when TRUST_PROXY_HEADERS is not true
    for i in range(3):
        dep(_make_request("203.0.113.5", headers={"x-forwarded-for": f"10.0.0.{i}"}))

    with pytest.raises(HTTPException) as exc_info:
        dep(_make_request("203.0.113.5", headers={"x-forwarded-for": "10.0.0.99"}))
    assert exc_info.value.status_code == 429

    # Different real client IP is unaffected
    dep(_make_request("203.0.113.6"))
