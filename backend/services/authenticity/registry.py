"""Compatibility exports for the authenticity issuer registry."""

from backend.services.authenticity.issuers.registry import get_allowlisted_hosts

def get_allowed_domains() -> frozenset[str]:
    """Return the exact host allowlist used by safe issuer fetching."""
    return get_allowlisted_hosts()
