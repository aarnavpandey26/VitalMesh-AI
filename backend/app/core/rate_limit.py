"""
Process-local sliding-window rate limiter for VitalMesh AI.

Limitation:
- Stores counters in-memory within the active Python process. On multi-worker
  deployments (e.g., multiple Gunicorn/Uvicorn workers), limits apply per worker
  process rather than globally across instances; a shared Redis store is
  recommended for distributed enforcement.
- Client identification uses the direct socket peer (`request.client.host`)
  rather than trusting arbitrary `X-Forwarded-For` headers.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable
import math
import threading
import time

from fastapi import HTTPException, Request, status

from app.core.config import Settings, get_settings

_LOCK = threading.Lock()
_BUCKETS: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def reset_rate_limits() -> None:
    """Clear all in-memory rate-limit counters (intended for unit/security tests)."""
    with _LOCK:
        _BUCKETS.clear()


def check_rate_limit(bucket: str, client_key: str, max_per_minute: int) -> None:
    """Record a request hit and raise HTTP 429 if the 60s sliding window is exceeded."""
    now = time.monotonic()
    cutoff = now - 60.0
    key = (bucket, client_key)

    with _LOCK:
        dq = _BUCKETS[key]
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= max_per_minute:
            retry_after = max(1, math.ceil(60.0 - (now - dq[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {bucket} ({max_per_minute}/min). Retry in {retry_after}s.",
                headers={"Retry-After": str(retry_after)},
            )
        dq.append(now)


def rate_limit(bucket: str, limit_getter: Callable[[Settings], int]):
    """FastAPI dependency enforcing a configurable per-minute process-local limit."""

    def _dependency(request: Request) -> None:
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return
        client_host = request.client.host if request.client and request.client.host else "unknown"
        limit = max(1, int(limit_getter(settings)))
        check_rate_limit(bucket, client_host, limit)

    return _dependency
