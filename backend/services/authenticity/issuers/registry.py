"""Adapter registry and exact issuer-host allowlist."""

from urllib.parse import urlsplit

from backend.services.authenticity.issuers.adapters import ISSUER_ADAPTERS
from backend.services.authenticity.issuers.base import IssuerAdapter

_GOOGLE_PLATFORM_HOSTS = {
    "credly.com",
    "www.credly.com",
    "accredible.com",
    "www.accredible.com",
}


def get_allowlisted_hosts() -> frozenset[str]:
    """Return exact official hosts covered by registered adapters."""
    return frozenset(
        host.lower().rstrip(".")
        for adapter in ISSUER_ADAPTERS
        for host in adapter.allowed_hosts
    )


def find_adapter(
    url: str | None,
    evidence: object = None,
    ocr_text: str = "",
) -> IssuerAdapter | None:
    """Find an adapter without fetching; reject unregistered URL hosts first."""
    hostname = None
    if url:
        try:
            hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        except ValueError:
            return None
        if hostname not in get_allowlisted_hosts():
            return None

    if hostname:
        for adapter in ISSUER_ADAPTERS:
            if adapter.key == "open_badges" and adapter.matches_url(url or ""):
                return adapter
        for adapter in ISSUER_ADAPTERS:
            if adapter.matches_url(url or "") and adapter.matches_evidence(evidence, ocr_text):
                return adapter
        for adapter in ISSUER_ADAPTERS:
            if adapter.matches_url(url or ""):
                if (
                    adapter.key == "google"
                    and hostname in _GOOGLE_PLATFORM_HOSTS
                    and not adapter.matches_evidence(evidence, ocr_text)
                ):
                    continue
                return adapter
        return None

    for adapter in ISSUER_ADAPTERS:
        if adapter.matches_evidence(evidence, ocr_text):
            return adapter
    return None


def unmatched_issuer_signal(url: str | None) -> dict[str, str]:
    """Describe an unmatched issuer without making a network request."""
    hostname = None
    if url:
        try:
            hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        except ValueError:
            hostname = None
    if url and hostname not in get_allowlisted_hosts():
        return {
            "code": "verification_url_not_official",
            "severity": "critical",
            "message": "The certificate points to a verification URL outside the reviewed issuer host allowlist.",
        }
    return {
        "code": "unknown_issuer_domain",
        "severity": "warning",
        "message": "No reviewed issuer adapter is available for this certificate.",
    }
