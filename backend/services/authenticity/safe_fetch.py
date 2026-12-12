"""SSRF-safe bounded HTTP GETs to explicitly registered certificate issuers."""

import ipaddress
import logging
import socket
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from backend.services.authenticity.issuers.registry import get_allowlisted_hosts

logger = logging.getLogger(__name__)
USER_AGENT = "CertiFlow-AuthenticityVerifier/1.0 (+https://certiflow.app)"
MAX_REDIRECTS = 3
MAX_RETRIES = 1


class SafeFetchError(Exception):
    """Base exception for issuer fetch failures."""


class DomainNotAllowedError(SafeFetchError):
    """Raised when a URL host is not registered as an official issuer domain."""


class UnsafeAddressError(SafeFetchError):
    """Raised when DNS resolves to a non-public or otherwise unsafe address."""


class FetchTimeoutError(SafeFetchError):
    """Raised when the issuer request times out after one retry."""


class FetchHTTPError(SafeFetchError):
    """Raised when the request receives an HTTP error or cannot be completed."""

    def __init__(
        self,
        message: str,
        status: int | None = None,
        final_url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.final_url = final_url


class ResponseTooLargeError(SafeFetchError):
    """Raised when an issuer response exceeds the configured byte limit."""


@dataclass(frozen=True)
class FetchResult:
    """Bounded response data returned by safe_get."""

    final_url: str
    status: int
    content_type: str | None
    text: str | None
    bytes: bytes
    json_responses: tuple[object, ...] = ()


class _PinnedIPTransport(httpx.BaseTransport):
    """Send requests to a previously checked IP while retaining hostname TLS identity."""

    def __init__(self, address: str) -> None:
        self._address = address
        self._transport = httpx.HTTPTransport(trust_env=False)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        hostname = request.url.host
        pinned_url = request.url.copy_with(host=self._address)
        extensions = dict(request.extensions)
        extensions["sni_hostname"] = hostname.encode("ascii")
        pinned_request = httpx.Request(
            request.method,
            pinned_url,
            headers=request.headers,
            content=request.stream,
            extensions=extensions,
        )
        return self._transport.handle_request(pinned_request)

    def close(self) -> None:
        self._transport.close()


def _normalize_hostname(hostname: str) -> str:
    """Normalize a DNS hostname to its ASCII representation."""
    try:
        return hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise DomainNotAllowedError("Issuer URL contains an invalid hostname.") from exc


def _is_allowlisted(hostname: str) -> bool:
    """Match a host only to an exact registered domain or its dot-delimited subdomain."""
    normalized_host = _normalize_hostname(hostname)
    for allowed_host in get_allowlisted_hosts():
        normalized_host_entry = _normalize_hostname(allowed_host)
        if normalized_host == normalized_host_entry:
            return True
    return False


def _prepare_url(url: str) -> str:
    """Validate scheme, host, credentials, and allowlist before DNS lookup."""
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        if not hostname or parsed.username is not None or parsed.password is not None:
            raise DomainNotAllowedError("Issuer URL must have a hostname and no embedded credentials.")
        port = parsed.port
    except ValueError as exc:
        raise DomainNotAllowedError("Issuer URL is malformed.") from exc

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise DomainNotAllowedError("Only HTTP or HTTPS issuer URLs are supported.")
    if not _is_allowlisted(hostname):
        raise DomainNotAllowedError(f"Issuer host '{hostname}' is not allowlisted.")

    if scheme == "http":
        if port not in {None, 80}:
            raise DomainNotAllowedError("Cleartext HTTP is only allowed on port 80 for HTTPS upgrade.")
        scheme = "https"
        port = None
    elif port not in {None, 443}:
        raise DomainNotAllowedError("Issuer HTTPS requests are restricted to the default port.")

    host = _normalize_hostname(hostname)
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((scheme, netloc, parsed.path or "/", parsed.query, ""))


def _is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Accept only globally routable unicast addresses."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return _is_public_address(address.ipv4_mapped)
    return (
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_reserved
        and not address.is_unspecified
        and not getattr(address, "is_site_local", False)
    )


def _resolve_and_validate(hostname: str) -> list[str]:
    """Resolve every address and reject the host if any answer is unsafe."""
    try:
        literal_address = ipaddress.ip_address(hostname)
    except ValueError:
        literal_address = None

    if literal_address is not None:
        if not _is_public_address(literal_address):
            raise UnsafeAddressError(f"Issuer host '{hostname}' resolves to an unsafe address.")
        return [str(literal_address)]

    try:
        results = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeAddressError(f"Unable to safely resolve issuer host '{hostname}'.") from exc
    if not results:
        raise UnsafeAddressError(f"Issuer host '{hostname}' has no DNS addresses.")

    addresses: list[str] = []
    for result in results:
        address_text = result[4][0].split("%", maxsplit=1)[0]
        try:
            address = ipaddress.ip_address(address_text)
        except ValueError as exc:
            raise UnsafeAddressError(f"Issuer host '{hostname}' returned an invalid DNS address.") from exc
        if not _is_public_address(address):
            raise UnsafeAddressError(f"Issuer host '{hostname}' resolves to an unsafe address.")
        addresses.append(str(address))
    return addresses


def _decode_text(content: bytes, content_type: str | None) -> str | None:
    """Decode textual response media types using their declared charset when available."""
    if not content_type:
        return None
    media_type, *parameters = content_type.split(";")
    if not (
        media_type.strip().lower().startswith("text/")
        or media_type.strip().lower() in {"application/json", "application/xml", "application/xhtml+xml"}
        or media_type.strip().lower().endswith("+json")
        or media_type.strip().lower().endswith("+xml")
    ):
        return None

    encoding = "utf-8"
    for parameter in parameters:
        key, separator, value = parameter.strip().partition("=")
        if separator and key.lower() == "charset":
            encoding = value.strip().strip("\"'") or "utf-8"
            break
    try:
        return content.decode(encoding, errors="replace")
    except LookupError:
        return content.decode("utf-8", errors="replace")


def _request_once(
    url: str,
    *,
    max_bytes: int,
    timeout: float,
    transport: httpx.BaseTransport | None,
    pinned_address: str,
) -> tuple[int, httpx.Headers, bytes]:
    """Perform one isolated GET with no cookie jar or caller-controlled headers."""
    request_transport = transport or _PinnedIPTransport(pinned_address)
    with httpx.Client(
        transport=request_transport,
        follow_redirects=False,
        trust_env=False,
        timeout=timeout,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json,text/plain,*/*"},
    ) as client:
        with client.stream("GET", url) as response:
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > max_bytes:
                        raise ResponseTooLargeError(
                            f"Issuer response exceeded the {max_bytes}-byte limit."
                        )
                except ValueError:
                    pass

            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > max_bytes:
                    raise ResponseTooLargeError(
                        f"Issuer response exceeded the {max_bytes}-byte limit."
                    )
            return response.status_code, response.headers, bytes(body)


def safe_get(
    url: str,
    *,
    max_bytes: int = 2_000_000,
    timeout: float = 10,
    transport: httpx.BaseTransport | None = None,
) -> FetchResult:
    """GET a small issuer response after allowlist, DNS, and redirect validation."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be greater than zero.")
    if timeout <= 0:
        raise ValueError("timeout must be greater than zero.")

    current_url = _prepare_url(url)
    redirect_count = 0
    retries = 0

    while True:
        parsed = urlsplit(current_url)
        if not parsed.hostname:
            raise DomainNotAllowedError("Issuer URL has no hostname.")
        addresses = _resolve_and_validate(parsed.hostname)

        try:
            status, headers, body = _request_once(
                current_url,
                max_bytes=max_bytes,
                timeout=timeout,
                transport=transport,
                pinned_address=addresses[0],
            )
        except httpx.TimeoutException as exc:
            if retries < MAX_RETRIES:
                retries += 1
                continue
            raise FetchTimeoutError("Issuer request timed out.") from exc
        except ResponseTooLargeError:
            raise
        except httpx.HTTPError as exc:
            raise FetchHTTPError("Issuer request could not be completed.") from exc

        if status in {301, 302, 303, 307, 308}:
            location = headers.get("location")
            if not location or redirect_count >= MAX_REDIRECTS:
                raise FetchHTTPError("Issuer redirect limit exceeded.", status=status)
            redirect_count += 1
            retries = 0
            current_url = _prepare_url(urljoin(current_url, location))
            continue

        if 500 <= status <= 599 and retries < MAX_RETRIES:
            retries += 1
            time.sleep(0.1)
            continue
        if status >= 400:
            raise FetchHTTPError(
                f"Issuer returned HTTP {status}.",
                status=status,
                final_url=current_url,
            )
        if status >= 300:
            raise FetchHTTPError(f"Issuer returned unexpected HTTP {status}.", status=status)

        content_type = headers.get("content-type")
        return FetchResult(
            final_url=current_url,
            status=status,
            content_type=content_type,
            text=_decode_text(body, content_type),
            bytes=body,
        )
