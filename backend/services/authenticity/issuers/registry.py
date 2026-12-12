"""Adapter registry and exact issuer-host allowlist."""

from urllib.parse import urlsplit

from rapidfuzz import fuzz

from backend.services.authenticity.issuers.adapters import ISSUER_ADAPTERS
from backend.services.authenticity.issuers.base import IssuerAdapter

_GOOGLE_PLATFORM_HOSTS = {
    "credly.com",
    "www.credly.com",
    "accredible.com",
    "www.accredible.com",
}
_KNOWN_ISSUER_BRANDS = (
    "coursera",
    "credly",
    "udemy",
    "nptel",
    "microsoft",
    "google",
    "accredible",
    "linkedin",
    "aws",
    "amazon",
)


def _is_official_aws_host(hostname: str) -> bool:
    return hostname == "amazon.com" or hostname.endswith(".amazon.com") or (
        hostname == "amazonaws.com" or hostname.endswith(".amazonaws.com")
    )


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


def is_known_issuer_lookalike(url: str | None) -> bool:
    """Return whether an unsupported host imitates a reviewed issuer brand."""
    if not url:
        return False
    try:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if not hostname or hostname in get_allowlisted_hosts() or _is_official_aws_host(hostname):
        return False
    labels = hostname.split(".")
    return any(
        any(
            label == brand or brand in label or fuzz.ratio(label, brand) >= 82
            for label in labels
        )
        or brand in hostname
        for brand in _KNOWN_ISSUER_BRANDS
    )


def unmatched_issuer_signal(url: str | None) -> dict[str, str]:
    """Describe an unmatched issuer without making a network request."""
    hostname = None
    if url:
        try:
            hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        except ValueError:
            hostname = None
    if url and hostname not in get_allowlisted_hosts() and is_known_issuer_lookalike(url):
        return {
            "code": "verification_url_not_official",
            "severity": "critical",
            "message": "The certificate points to a verification URL outside the reviewed issuer host allowlist.",
        }
    return {
        "code": "issuer_not_supported",
        "severity": "info",
        "message": "Issuer not supported yet; no reviewed verification adapter is available.",
    }
