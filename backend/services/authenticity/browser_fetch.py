"""Serialized Playwright fetches for issuer pages that need browser rendering."""

import asyncio
import atexit
import ipaddress
import json
import logging
import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from backend.services.authenticity.issuers.base import IssuerUnavailableError

logger = logging.getLogger(__name__)
NAVIGATION_TIMEOUT_SECONDS = 15
TOTAL_TIMEOUT_SECONDS = 25
MAX_JSON_RESPONSE_BYTES = 200_000
MAX_JSON_RESPONSES = 20
MAX_PAGE_TEXT_CHARS = 20_000
_BLOCKER_PATTERN = re.compile(
    r"\b(?:captcha|cloudflare|security challenge|verify you are human|"
    r"access denied|sign in to continue|login required|enable javascript)\b",
    re.IGNORECASE,
)
_BLOCKED_RESOURCE_TYPES = {"image", "media", "font"}
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class BrowserFetchResult:
    """Page evidence gathered by the isolated browser worker."""

    final_url: str
    status: int
    page_title: str
    visible_text: str
    html: str
    json_responses: tuple[object, ...]
    screenshot_path: str | None


class BrowserFetchUnavailableError(IssuerUnavailableError):
    """Issuer page could not be read; optional evidence is retained for diagnostics."""

    def __init__(
        self,
        reason: str,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(reason)
        self.evidence = evidence or {}


_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="issuer-browser")
_STATE: dict[str, Any] = {
    "playwright": None,
    "browser": None,
    "page_count": 0,
}


def _is_public_address(value: str) -> bool:
    address = ipaddress.ip_address(value.split("%", maxsplit=1)[0])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return bool(
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_reserved
        and not address.is_multicast
        and not address.is_unspecified
    )


def _validate_request_url(url: str) -> None:
    """Reject non-web URLs and hosts resolving to any non-public address."""
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Malformed issuer request URL.") from exc
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 80, 443}
    ):
        raise ValueError("Issuer requests must use public HTTP(S) hosts.")

    try:
        addresses = [str(ipaddress.ip_address(hostname))]
    except ValueError:
        try:
            addresses = [
                result[4][0].split("%", maxsplit=1)[0]
                for result in socket.getaddrinfo(
                    hostname,
                    port or (443 if parsed.scheme.lower() == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            ]
        except socket.gaierror as exc:
            raise ValueError("Issuer host could not be safely resolved.") from exc
    if not addresses or any(not _is_public_address(address) for address in addresses):
        raise ValueError("Issuer host resolved to a non-public address.")


def _site_key(hostname: str) -> str:
    host = hostname.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    labels = host.split(".")
    return ".".join(labels[-2:]) if len(labels) > 1 else host


def _visible_page_text(page: Any) -> str:
    text = page.locator("body").inner_text(timeout=2_000)
    return re.sub(r"\s+", " ", text).strip()[:MAX_PAGE_TEXT_CHARS]


def _start_browser() -> None:
    if _STATE["browser"] is not None:
        return
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise IssuerUnavailableError("browser_unavailable") from exc

    if _STATE["playwright"] is None:
        _STATE["playwright"] = sync_playwright().start()
    try:
        _STATE["browser"] = _STATE["playwright"].chromium.launch(headless=True)
    except Exception as exc:
        from playwright.sync_api import Error as PlaywrightError

        if isinstance(exc, PlaywrightError):
            raise IssuerUnavailableError("browser_unavailable") from exc
        raise


def _fetch_on_worker(
    url: str,
    *,
    holder_name: str,
    credential_id: str | None,
    check_id: int | None,
    upload_dir: str | Path | None,
) -> BrowserFetchResult:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    try:
        _validate_request_url(url)
    except ValueError as exc:
        raise IssuerUnavailableError("unsafe_url") from exc

    deadline = time.monotonic() + TOTAL_TIMEOUT_SECONDS
    _start_browser()
    browser = _STATE["browser"]
    if browser is None:
        raise IssuerUnavailableError("browser_unavailable")

    origin_host = urlsplit(url).hostname or ""
    json_responses: list[object] = []
    unsafe_requests: list[str] = []
    context = None
    response = None
    try:
        context = browser.new_context(
            user_agent=_USER_AGENT,
            locale="en-US",
            viewport={"width": 1366, "height": 900},
        )
        page = context.new_page()
        page.set_default_timeout(2_000)

        def guard_request(route: Any) -> None:
            request = route.request
            try:
                _validate_request_url(request.url)
            except ValueError:
                unsafe_requests.append(request.url)
                route.abort()
                return
            is_first_document = (
                request.is_navigation_request() and request.frame == page.main_frame
            )
            if request.resource_type in _BLOCKED_RESOURCE_TYPES and not is_first_document:
                route.abort()
                return
            route.continue_()

        def collect_json_response(response_item: Any) -> None:
            if len(json_responses) >= MAX_JSON_RESPONSES:
                return
            try:
                response_host = urlsplit(response_item.url).hostname or ""
                if _site_key(response_host) != _site_key(origin_host):
                    return
                content_type = str(
                    response_item.headers.get("content-type", "")
                ).casefold()
                if (
                    "application/json" not in content_type
                    and "+json" not in content_type
                ):
                    return
                content_length = response_item.headers.get("content-length")
                if content_length and int(content_length) > MAX_JSON_RESPONSE_BYTES:
                    return
                body = response_item.body()
                if len(body) > MAX_JSON_RESPONSE_BYTES:
                    return
                json_responses.append(
                    json.loads(body.decode("utf-8", errors="replace"))
                )
            except (ValueError, TypeError, PlaywrightError) as exc:
                logger.debug(
                    "Skipping issuer JSON response error_type=%s",
                    exc.__class__.__name__,
                )

        page.route("**/*", guard_request)
        page.on("response", collect_json_response)
        navigation_timeout = min(
            NAVIGATION_TIMEOUT_SECONDS * 1000,
            max(1, int((deadline - time.monotonic()) * 1000)),
        )
        response = page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=navigation_timeout,
        )
        if response is None:
            raise IssuerUnavailableError("page_unavailable")

        remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
        try:
            page.wait_for_load_state(
                "networkidle",
                timeout=min(10_000, remaining_ms),
            )
        except PlaywrightTimeoutError:
            pass

        search_terms = [
            value.strip().casefold()
            for value in (holder_name, credential_id)
            if value and value.strip()
        ]
        search_terms.extend(
            ("verified", "valid", "not found", "invalid", "expired", "revoked")
        )
        remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
        try:
            page.wait_for_function(
                """terms => {
                    const text = (document.body?.innerText || '').toLowerCase();
                    return terms.some(term => text.includes(term));
                }""",
                arg=search_terms,
                timeout=min(8_000, remaining_ms),
            )
        except PlaywrightTimeoutError:
            pass

        visible_text = _visible_page_text(page)
        page_title = page.title()
        final_url = page.url
        screenshot_path: str | None = None
        if check_id is not None:
            base_dir = Path(
                upload_dir
                or os.getenv("UPLOAD_DIR", "./backend/uploads")
            ).resolve()
            evidence_dir = base_dir / "evidence"
            evidence_dir.mkdir(parents=True, exist_ok=True)
            screenshot_file = evidence_dir / f"{check_id}.png"
            page.screenshot(path=str(screenshot_file), full_page=True, type="png")
            screenshot_path = str(screenshot_file)

        evidence = {
            "input_url": url,
            "final_url": final_url,
            "http_status": response.status,
            "page_title": page_title,
            "visible_text": visible_text[:500],
            "visible_text_length": len(visible_text),
            "json_response_count": len(json_responses),
        }
        if _BLOCKER_PATTERN.search(f"{page_title} {visible_text}"):
            logger.info("Issuer page blocked by challenge: %s", json.dumps(evidence))
            raise BrowserFetchUnavailableError("blocked", evidence)

        return BrowserFetchResult(
            final_url=final_url,
            status=response.status,
            page_title=page_title,
            visible_text=visible_text,
            html=page.content(),
            json_responses=tuple(json_responses),
            screenshot_path=screenshot_path,
        )
    except PlaywrightTimeoutError as exc:
        reason = "unsafe_request" if unsafe_requests else "timeout"
        raise IssuerUnavailableError(reason) from exc
    except PlaywrightError as exc:
        reason = "unsafe_request" if unsafe_requests else "browser_error"
        raise IssuerUnavailableError(reason) from exc
    finally:
        if context is not None:
            try:
                context.close()
            except PlaywrightError as exc:
                logger.warning(
                    "Unable to close issuer browser context error_type=%s",
                    exc.__class__.__name__,
                )
        _STATE["page_count"] += 1
        if _STATE["page_count"] >= 50:
            try:
                browser.close()
            except PlaywrightError as exc:
                logger.warning(
                    "Unable to recycle issuer browser error_type=%s",
                    exc.__class__.__name__,
                )
            _STATE["browser"] = None
            _STATE["page_count"] = 0


def fetch_browser_page(
    url: str,
    *,
    holder_name: str = "",
    credential_id: str | None = None,
    check_id: int | None = None,
    upload_dir: str | Path | None = None,
) -> BrowserFetchResult:
    """Fetch an issuer page on one serialized worker, never on an event-loop thread."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "Use fetch_browser_page_async() from an asyncio event loop."
        )

    future = _WORKER.submit(
        _fetch_on_worker,
        url,
        holder_name=holder_name,
        credential_id=credential_id,
        check_id=check_id,
        upload_dir=upload_dir,
    )
    try:
        return future.result(timeout=TOTAL_TIMEOUT_SECONDS + 3)
    except FutureTimeoutError as exc:
        future.cancel()
        raise IssuerUnavailableError("timeout") from exc


async def fetch_browser_page_async(
    url: str,
    *,
    holder_name: str = "",
    credential_id: str | None = None,
    check_id: int | None = None,
    upload_dir: str | Path | None = None,
) -> BrowserFetchResult:
    """Async wrapper for callers running on an asyncio event loop."""
    return await asyncio.to_thread(
        fetch_browser_page,
        url,
        holder_name=holder_name,
        credential_id=credential_id,
        check_id=check_id,
        upload_dir=upload_dir,
    )


def _close_browser() -> None:
    browser = _STATE.get("browser")
    if browser is not None:
        browser.close()
        _STATE["browser"] = None
    playwright = _STATE.get("playwright")
    if playwright is not None:
        playwright.stop()
        _STATE["playwright"] = None


def _shutdown_worker() -> None:
    if _STATE.get("playwright") is None:
        return
    try:
        _WORKER.submit(_close_browser).result(timeout=5)
    except Exception as exc:
        logger.debug("Browser shutdown error_type=%s", exc.__class__.__name__)
    _WORKER.shutdown(wait=False, cancel_futures=True)


atexit.register(_shutdown_worker)
