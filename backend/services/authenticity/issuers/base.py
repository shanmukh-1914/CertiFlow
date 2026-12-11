"""Interfaces and shared response types for issuer verification adapters."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar, Protocol
from urllib.parse import urlsplit


class IssuerUnavailableError(Exception):
    """The issuer record could not be read reliably."""

    def __init__(self, reason: str, message: str | None = None) -> None:
        self.reason = reason
        super().__init__(message or f"Issuer verification is unavailable: {reason}.")


@dataclass
class IssuerRecord:
    """Credential data read from an issuer-controlled source."""

    found: bool
    holder_name: str | None = None
    title: str | None = None
    issuer_org: str | None = None
    issue_date: str | None = None
    expiry_date: str | None = None
    credential_id: str | None = None
    extra: dict[str, object] = field(default_factory=dict)
    source_url: str | None = None
    raw_excerpt: str = ""

    def __post_init__(self) -> None:
        self.raw_excerpt = self.raw_excerpt[:2000]


class FetchResponse(Protocol):
    """Small response protocol implemented by the safe fetcher."""

    final_url: str
    status: int
    content_type: str | None
    text: str | None
    bytes: bytes


class IssuerAdapter(ABC):
    """Base interface for a single issuer or credential platform."""

    key: ClassVar[str]
    display_name: ClassVar[str]
    allowed_hosts: ClassVar[set[str]]

    def matches_url(self, url: str) -> bool:
        """Return whether the URL uses one of this adapter's exact allowed hosts."""
        try:
            parsed = urlsplit(url)
        except ValueError:
            return False
        hostname = (parsed.hostname or "").rstrip(".").lower()
        return (
            parsed.scheme.lower() in {"http", "https"}
            and hostname in {host.lower().rstrip(".") for host in self.allowed_hosts}
        )

    @abstractmethod
    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        """Return whether extracted evidence names or identifies this issuer."""

    @abstractmethod
    def build_verification_url(self, credential_id: str) -> str | None:
        """Build a URL only when the official verification route is known."""

    @abstractmethod
    def lookup(
        self,
        url_or_id: str,
        fetch: "FetchFunction",
    ) -> IssuerRecord | None:
        """Read a credential from an official issuer URL or identifier."""


class FetchFunction(Protocol):
    """Callable interface accepted by adapter lookups."""

    def __call__(self, url: str) -> FetchResponse:
        """Fetch a URL using the application's SSRF-safe HTTP client."""
