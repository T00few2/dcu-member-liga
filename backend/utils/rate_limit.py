"""Small in-process limiter for public endpoints."""

from __future__ import annotations

import time
from collections import defaultdict, deque

_hits: dict[str, deque[float]] = defaultdict(deque)
_MAX_KEYS = 10_000
_IDLE_SECONDS = 3600


def _drop_idle_keys(now: float) -> None:
    """Forget callers not seen for an hour, so made-up keys cannot fill the memory."""
    for key, bucket in list(_hits.items()):
        if not bucket or bucket[-1] <= now - _IDLE_SECONDS:
            _hits.pop(key, None)


def allow(key: str, limit: int, window_seconds: int) -> bool:
    now = time.monotonic()
    if len(_hits) > _MAX_KEYS:
        _drop_idle_keys(now)
    bucket = _hits[key]
    cutoff = now - window_seconds
    while bucket and bucket[0] <= cutoff:
        bucket.popleft()
    if len(bucket) >= limit:
        return False
    bucket.append(now)
    return True


def client_ip() -> str:
    """The caller's address as Google saw it.

    Google appends it last to X-Forwarded-For; everything before it comes from the caller and
    can be made up.
    """
    from flask import request

    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[-1].strip() or "unknown"
    return request.remote_addr or "unknown"
