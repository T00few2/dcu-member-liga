"""Segments Zwift also records on the pen lead-in.

Sauce lists a banner twice when the same arch is crossed before the start
banner and again on the lap. The lead-in row has a negative offset and finishes
at the banner. Zwift segment-results include that pass, ahead of the first
race-lap crossing. It is not sprint count 1.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any

_BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
# A lead-in arch can be listed a few metres past the banner (measurement noise).
_BANNER_TOLERANCE_M = 15.0


def finishes_on_leadin(offset: float, distance: float) -> bool:
    """True when this listing is a full pass that ends at the start banner."""
    if offset >= 0:
        return False
    return offset + max(0.0, distance) <= _BANNER_TOLERANCE_M


@lru_cache(maxsize=1)
def _routes() -> list[dict[str, Any]]:
    path = os.path.join(_BASE_DIR, "data", "routes.json")
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, list) else []


def leadin_segment_ids(route_id: int | str | None) -> set[str]:
    """Segment ids with a lead-in pass and a separate pass on the lap."""
    if route_id is None or str(route_id).strip() == "":
        return set()
    route = next((item for item in _routes() if str(item.get("id")) == str(route_id)), None)
    if not route:
        return set()

    leadin: set[str] = set()
    on_lap: set[str] = set()
    for entry in route.get("segments") or []:
        if not isinstance(entry, dict) or entry.get("id") is None:
            continue
        seg_id = str(entry.get("id"))
        try:
            offset = float(entry.get("offset"))
            distance = float(entry.get("distance") or 0)
        except (TypeError, ValueError):
            continue
        if finishes_on_leadin(offset, distance):
            leadin.add(seg_id)
        elif offset >= 0 and not entry.get("leadinOnly"):
            on_lap.add(seg_id)
    return leadin & on_lap
