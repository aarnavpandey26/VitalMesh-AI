"""
Lightweight thread-safe TTL cache for expensive read-only intelligence computations.

All inventory, transfer, purchase order, safety-stock, and seed mutations MUST call
`invalidate_hospital(hospital_id)` or `invalidate_all()` after committing so cached
views never serve stale stock or reservation data.
"""

from __future__ import annotations

import threading
import time
from typing import Any

_LOCK = threading.RLock()
_STORE: dict[tuple[str, int, Any], tuple[float, Any]] = {}
DEFAULT_TTL_SECONDS = 45.0


def get_cached(namespace: str, hospital_id: int, key: Any = None) -> Any | None:
    full_key = (namespace, hospital_id, key)
    now = time.monotonic()
    with _LOCK:
        entry = _STORE.get(full_key)
        if entry is None:
            return None
        expires_at, value = entry
        if now >= expires_at:
            _STORE.pop(full_key, None)
            return None
        return value


def set_cached(
    namespace: str,
    hospital_id: int,
    key: Any,
    value: Any,
    ttl_seconds: float = DEFAULT_TTL_SECONDS,
) -> None:
    full_key = (namespace, hospital_id, key)
    with _LOCK:
        _STORE[full_key] = (time.monotonic() + ttl_seconds, value)


def invalidate_hospital(hospital_id: int) -> None:
    """Invalidate hospital-scoped caches and network-wide caches that depend on peer state."""
    with _LOCK:
        to_delete = [
            k
            for k in _STORE
            if k[1] == hospital_id or k[0] in {"network_directory", "medicine_exchange", "expiry_rescue", "procurement_plan"}
        ]
        for k in to_delete:
            _STORE.pop(k, None)


def invalidate_all() -> None:
    with _LOCK:
        _STORE.clear()
