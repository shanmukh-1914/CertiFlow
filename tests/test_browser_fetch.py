"""Network-free tests for browser fetch URL guards and event-loop handling."""

import asyncio

import pytest

from backend.services.authenticity import browser_fetch


def test_browser_fetch_rejects_private_literal_addresses() -> None:
    with pytest.raises(ValueError, match="non-public"):
        browser_fetch._validate_request_url("https://127.0.0.1/credential")


def test_browser_fetch_rejects_private_dns_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        browser_fetch.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (2, 1, 6, "", ("10.0.0.8", 443)),
        ],
    )

    with pytest.raises(ValueError, match="non-public"):
        browser_fetch._validate_request_url("https://issuer.example/credential")


def test_sync_browser_fetch_refuses_to_block_an_event_loop() -> None:
    async def call_sync_fetch() -> None:
        with pytest.raises(RuntimeError, match="fetch_browser_page_async"):
            browser_fetch.fetch_browser_page("https://www.credly.com/badges/example")

    asyncio.run(call_sync_fetch())
