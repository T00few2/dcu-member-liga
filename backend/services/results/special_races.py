"""
Special events: stage-race events with seasonClass == "special".

Races attached to a special event carry a denormalized ``special`` map
(``{"eventId": ..., "divisionRating": "league" | "velo2"}``). They are scored
and get an event GC like any other event, but never count toward season
standings, classifications, division locks or predictor/agent data.
"""
from __future__ import annotations

from typing import Any, Iterable

from services.category_engine import ZR_CATEGORIES

SEASON_CLASS_SPECIAL = "special"
DIVISION_RATING_LEAGUE = "league"
DIVISION_RATING_VELO2 = "velo2"
DIVISION_RATINGS = (DIVISION_RATING_LEAGUE, DIVISION_RATING_VELO2)


def is_special_event(event: dict[str, Any] | None) -> bool:
    if not isinstance(event, dict):
        return False
    return str(event.get("seasonClass") or "").strip().lower() == SEASON_CLASS_SPECIAL


def event_division_rating(event: dict[str, Any] | None) -> str:
    raw = str((event or {}).get("divisionRating") or "").strip().lower()
    return raw if raw in DIVISION_RATINGS else DIVISION_RATING_LEAGUE


def special_marker(event: dict[str, Any]) -> dict[str, str]:
    """The ``special`` map stored on a race attached to a special event."""
    return {
        "eventId": str(event.get("id") or ""),
        "divisionRating": event_division_rating(event),
    }


def is_special_race(race: dict[str, Any] | None) -> bool:
    if not isinstance(race, dict):
        return False
    special = race.get("special")
    return isinstance(special, dict) and bool(special.get("eventId"))


def race_counts_for_season(race: dict[str, Any] | None) -> bool:
    """False for races that belong to a special (non-counting) event."""
    return not is_special_race(race)


def race_division_rating(race: dict[str, Any] | None) -> str:
    if not is_special_race(race):
        return DIVISION_RATING_LEAGUE
    raw = str((race or {}).get("special", {}).get("divisionRating") or "").strip().lower()
    return raw if raw in DIVISION_RATINGS else DIVISION_RATING_LEAGUE


def race_uses_velo2(race: dict[str, Any] | None) -> bool:
    return race_division_rating(race) == DIVISION_RATING_VELO2


def counting_races(races: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [race for race in races if race_counts_for_season(race)]


def counting_races_by_id(races_by_id: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {rid: race for rid, race in races_by_id.items() if race_counts_for_season(race)}


def counting_events(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if not is_special_event(event)]


def velo2_category(user: dict[str, Any] | None) -> str | None:
    """ZwiftRacing vELO2 category name (e.g. "Sapphire") used for special races.

    Highest of the last 30 days (``velo2Max30Category``) when ZwiftRacing has
    one, otherwise the current vELO2 category. None when the rider has no vELO2.
    """
    zr = (user or {}).get("zwiftRacing") or {}
    if not isinstance(zr, dict):
        return None
    for key in ("velo2Max30Category", "velo2Category"):
        value = zr.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


# ZwiftRacing's category ladder, top to bottom. Its position matches the API's
# category number (verified against the live API: Diamond = 1 … Copper = 10).
VELO2_CATEGORY_ORDER = [name for name, _lower, _upper in ZR_CATEGORIES]


def division_name(number: int) -> str:
    """Letter name for a vELO2 division, e.g. 1 -> "A", 3 -> "C".

    Letters rather than "N. Division" so they never read as a league division.
    """
    return chr(ord("A") + int(number) - 1)


def velo2_division(user: dict[str, Any] | None) -> str | None:
    """Division for vELO2 special races: the rider's vELO2 category, named by a letter.

    The ten vELO2 categories are kept as they are and named by their number:
    Diamond -> "A", Ruby -> "B", … Copper -> "J".
    """
    name = velo2_category(user)
    if not name:
        return None
    try:
        number = VELO2_CATEGORY_ORDER.index(name.strip().title()) + 1
    except ValueError:
        return None
    return division_name(number)


def velo2_division_names() -> list[str]:
    """All vELO2 division names, top to bottom."""
    return [division_name(i + 1) for i in range(len(VELO2_CATEGORY_ORDER))]


def signup_division_stale(signup: dict[str, Any] | None, *, velo2: bool) -> bool:
    """True when a signup's ligaCategory was taken under the other division rating.

    Signups store divisionRating ("velo2" or "league"); older ones have none and were
    taken under league divisions.
    """
    taken_velo2 = str((signup or {}).get("divisionRating") or "") == DIVISION_RATING_VELO2
    return taken_velo2 != bool(velo2)
