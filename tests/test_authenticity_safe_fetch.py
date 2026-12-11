import socket

import httpx
import pytest

from backend.services.authenticity import safe_fetch
from backend.services.authenticity.safe_fetch import (
    DomainNotAllowedError,
    FetchHTTPError,
    ResponseTooLargeError,
    UnsafeAddressError,
    safe_get,
)


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch, address: str = "8.8.8.8") -> None:
    """Resolve all test issuer names to a deterministic public address."""
    monkeypatch.setattr(
        safe_fetch.socket,
        "getaddrinfo",
        lambda hostname, port, type: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
        ],
    )


def _allow_test_issuer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        safe_fetch,
        "get_allowlisted_hosts",
        lambda: frozenset({"example.org", "verify.example.org"}),
    )


def test_safe_get_returns_allowlisted_response_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allowlisted public issuer responses are streamed and decoded without auth or cookies."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "verify.example.org"
        assert request.headers["user-agent"] == safe_fetch.USER_AGENT
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        return httpx.Response(
            200,
            headers={"content-type": "text/plain; charset=utf-8"},
            content="Issuer record found".encode(),
        )

    result = safe_get(
        "https://verify.example.org/credential/1",
        transport=httpx.MockTransport(handler),
    )

    assert result.final_url == "https://verify.example.org/credential/1"
    assert result.status == 200
    assert result.content_type == "text/plain; charset=utf-8"
    assert result.text == "Issuer record found"
    assert result.bytes == b"Issuer record found"


def test_safe_get_rejects_lookalike_domain_before_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A domain containing an allowlisted name as a substring is not trusted."""
    monkeypatch.setattr(safe_fetch, "get_allowlisted_hosts", lambda: frozenset({"coursera.org"}))

    with pytest.raises(DomainNotAllowedError):
        safe_get(
            "https://coursera.org.evil.com/verify/1",
            transport=httpx.MockTransport(lambda _request: httpx.Response(200)),
        )


def test_safe_get_requires_an_exact_allowlisted_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A trusted parent domain does not implicitly allow unregistered subdomains."""
    monkeypatch.setattr(safe_fetch, "get_allowlisted_hosts", lambda: frozenset({"example.org"}))

    with pytest.raises(DomainNotAllowedError):
        safe_get(
            "https://verify.example.org/credential",
            transport=httpx.MockTransport(lambda _request: httpx.Response(200)),
        )


def test_safe_get_upgrades_allowlisted_http_url_to_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An allowlisted HTTP URL is upgraded before any request is sent."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.scheme == "https"
        return httpx.Response(200, content=b"secure")

    result = safe_get("http://example.org/credential", transport=httpx.MockTransport(handler))
    assert result.final_url == "https://example.org/credential"


def test_safe_get_rejects_redirect_to_non_allowlisted_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redirect targets are independently allowlist-checked."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch)

    result_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal result_count
        result_count += 1
        return httpx.Response(302, headers={"location": "https://evil.example.net/redirect"})

    with pytest.raises(DomainNotAllowedError):
        safe_get("https://example.org/start", transport=httpx.MockTransport(handler))

    assert result_count == 1


def test_safe_get_rejects_private_dns_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even allowlisted names cannot resolve to private or loopback destinations."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch, "127.0.0.1")

    with pytest.raises(UnsafeAddressError):
        safe_get(
            "https://example.org/private",
            transport=httpx.MockTransport(lambda _request: httpx.Response(200)),
        )


def test_safe_get_rejects_oversized_response(monkeypatch: pytest.MonkeyPatch) -> None:
    """Response streams are aborted when their body exceeds the configured byte limit."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch)

    with pytest.raises(ResponseTooLargeError):
        safe_get(
            "https://example.org/large",
            max_bytes=8,
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(200, content=b"this response is too large")
            ),
        )


def test_safe_get_does_not_retry_client_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Client errors fail immediately without an additional request."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch)
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(404)

    with pytest.raises(FetchHTTPError) as error:
        safe_get("https://example.org/missing", transport=httpx.MockTransport(handler))

    assert error.value.status == 404
    assert request_count == 1


def test_safe_get_retries_server_errors_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A server error is retried once, and a successful retry is returned."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch)
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            return httpx.Response(503)
        return httpx.Response(200, content=b"recovered")

    result = safe_get("https://example.org/record", transport=httpx.MockTransport(handler))

    assert result.status == 200
    assert result.bytes == b"recovered"
    assert request_count == 2


def test_safe_get_retries_timeouts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A request timeout is retried once before returning a successful response."""
    _allow_test_issuer(monkeypatch)
    _mock_public_dns(monkeypatch)
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            raise httpx.ReadTimeout("temporary timeout")
        return httpx.Response(200, content=b"recovered")

    result = safe_get("https://example.org/record", transport=httpx.MockTransport(handler))

    assert result.status == 200
    assert result.bytes == b"recovered"
    assert request_count == 2
