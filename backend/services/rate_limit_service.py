"""Thread-safe in-memory sliding-window rate limiting for FastAPI routes."""

import os
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import HTTPException, Request, status

_LOCK = threading.Lock()
_BUCKETS: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def _get_client_ip(request: Request) -> str:
    """Return client IP from socket peer, ignoring spoofable headers unless TRUST_PROXY_HEADERS=true."""
    trust_proxy = os.getenv("TRUST_PROXY_HEADERS", "false").strip().lower() == "true"
    if trust_proxy:
        forwarded_for = request.headers.get("x-forwarded-for", "").strip()
        if forwarded_for:
            return forwarded_for.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def reset_rate_limits() -> None:
    """Clear all in-memory rate limit buckets (useful for isolated tests)."""
    with _LOCK:
        _BUCKETS.clear()


def rate_limit(
    bucket_name: str,
    max_requests: int,
    window_seconds: int,
    identity: str | None = None,
) -> Callable[[Request], None]:
    """Return a dependency enforcing limits per client IP or explicit identity."""

    def _dependency(request: Request) -> None:
        if os.getenv("RATE_LIMIT_ENABLED", "true").strip().lower() == "false":
            return

        client_key = identity or _get_client_ip(request)
        key = (bucket_name, client_key)
        now = time.monotonic()
        cutoff = now - window_seconds

        with _LOCK:
            timestamps = _BUCKETS[key]
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

            if len(timestamps) >= max_requests:
                retry_after = max(1, int(timestamps[0] + window_seconds - now) + 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests. Please wait a moment and try again.",
                    headers={"Retry-After": str(retry_after)},
                )

            timestamps.append(now)

    return _dependency
