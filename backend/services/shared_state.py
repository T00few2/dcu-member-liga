"""State shared by all backend servers through Firestore.

On race nights up to a hundred servers run at once and each has its own memory, so a lock
or cache in a module only stops a server from repeating *its own* work. Two helpers:

- `try_claim` / `release`: "I do this now", so only one server does a piece of work.
- `cached`: a value that is expensive to build, built by one server and read by the rest.
- `forget`: throw such a value away after a change, so the next request builds a new one.

A claim always runs out by itself, so a server that dies while holding one blocks nobody for
longer than the claim's length. Firestore errors are raised, not worked around.
"""
from __future__ import annotations

import gzip
import json
import time
from dataclasses import dataclass
from typing import Any, Callable

from google.api_core import exceptions as gexc

CLAIMS_COLLECTION = "shared_claims"
CACHE_COLLECTION = "shared_cache"

# Somebody else changed the claim between our read and our write: they have it.
_LOST_THE_RACE = (gexc.FailedPrecondition, gexc.AlreadyExists, gexc.NotFound, gexc.Aborted)

BUILD_CLAIM_SECONDS = 60.0
# While another server builds a newer value, an old one is served for this long at most.
STALE_RETRY_SECONDS = 3.0

_local: dict[str, tuple[float, Any]] = {}  # cache key -> (good until, value)


@dataclass(frozen=True)
class Claim:
    ref: Any
    update_time: Any


def _num(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def last_started(db: Any, name: str) -> float | None:
    """When the work was last claimed (epoch seconds), or None when never."""
    snap = db.collection(CLAIMS_COLLECTION).document(name).get()
    data = (snap.to_dict() or {}) if snap.exists else {}
    return _num(data.get("startedAt")) or None


def try_claim(
    db: Any, name: str, *, hold_seconds: float, min_interval: float = 0.0, now: float | None = None,
) -> Claim | None:
    """Claim a piece of work, or None when another server has it.

    Nobody else gets it for `hold_seconds` (until `release`), nor within `min_interval`
    seconds after this claim started. The write only succeeds if the claim is unchanged
    since it was read, so two servers can never both win.
    """
    now = time.time() if now is None else now
    record = {"startedAt": now, "until": now + hold_seconds}
    ref = db.collection(CLAIMS_COLLECTION).document(name)
    snap = ref.get()
    data = (snap.to_dict() or {}) if snap.exists else {}
    if now < _num(data.get("until")) or now - _num(data.get("startedAt")) < min_interval:
        return None
    try:
        if snap.exists:
            result = ref.update(record, option=db.write_option(last_update_time=snap.update_time))
        else:
            result = ref.create(record)
    except _LOST_THE_RACE:
        return None
    return Claim(ref, result.update_time)


def release(db: Any, claim: Claim | None) -> None:
    """Give the claim back early. Leaves it alone if it ran out and another server took it."""
    if claim is None:
        return
    try:
        claim.ref.update({"until": 0}, option=db.write_option(last_update_time=claim.update_time))
    except _LOST_THE_RACE:
        pass


def _read_cached(db: Any, key: str) -> tuple[float, Any] | None:
    """`(builtAt, value)` as stored, or None (also after `forget`)."""
    snap = db.collection(CACHE_COLLECTION).document(key).get()
    if not snap.exists:
        return None
    data = snap.to_dict() or {}
    if "data" not in data:
        return None
    return float(data["builtAt"]), json.loads(gzip.decompress(data["data"]))


def cached(
    db: Any, key: str, ttl_seconds: float, build: Callable[[], Any], *, max_stale_seconds: float = 3600.0,
    keep_local: bool = True,
) -> Any:
    """The value of `build()`, at most about `ttl_seconds` old and shared between servers.

    The value must be plain JSON with string keys. When it has run out, one server builds a
    new one; the others use the old one meanwhile (if it ran out less than
    `max_stale_seconds` ago) or build their own.

    With `keep_local=False` every call reads the shared copy (one document read) instead of
    trusting this server's memory, so `forget` takes effect on all servers at once.
    """
    now = time.time()

    def remember(until: float, value: Any) -> None:
        if keep_local:
            _local[key] = (until, value)

    hit = _local.get(key) if keep_local else None
    if hit and now < hit[0]:
        return hit[1]

    stored = _read_cached(db, key)
    if stored and now - stored[0] < ttl_seconds:
        remember(stored[0] + ttl_seconds, stored[1])
        return stored[1]

    claim = try_claim(db, f"cache:{key}", hold_seconds=BUILD_CLAIM_SECONDS)
    if claim is None and stored and now - stored[0] < ttl_seconds + max_stale_seconds:
        remember(now + STALE_RETRY_SECONDS, stored[1])
        return stored[1]
    try:
        if claim is not None:
            # Somebody may have stored a new value between our read and our claim.
            stored = _read_cached(db, key)
            if stored and now - stored[0] < ttl_seconds:
                remember(stored[0] + ttl_seconds, stored[1])
                return stored[1]
        value = build()
        remember(now + ttl_seconds, value)
        if claim is not None:
            _store(db, key, value, now)
        return value
    finally:
        release(db, claim)


def forget(db: Any, key: str, *, now: float | None = None) -> None:
    """Throw the shared value away. A build that started before this is not stored."""
    now = time.time() if now is None else now
    _local.pop(key, None)
    db.collection(CACHE_COLLECTION).document(key).set({"builtAt": 0, "forgottenAt": now})


def _store(db: Any, key: str, value: Any, built_at: float) -> None:
    """Store a value, unless it was forgotten after `built_at` (built from older data)."""
    blob = gzip.compress(json.dumps(value, ensure_ascii=False).encode("utf-8"), 6)
    record = {"builtAt": built_at, "data": blob}
    ref = db.collection(CACHE_COLLECTION).document(key)
    snap = ref.get()
    if not snap.exists:
        try:
            ref.create(record)
        except _LOST_THE_RACE:
            pass
        return
    if _num((snap.to_dict() or {}).get("forgottenAt")) >= built_at:
        return
    try:
        # Only if nobody forgot it (or stored a newer one) since we looked.
        ref.update(record, option=db.write_option(last_update_time=snap.update_time))
    except _LOST_THE_RACE:
        pass


def clear_local() -> None:
    """Forget this server's copies (tests)."""
    _local.clear()
