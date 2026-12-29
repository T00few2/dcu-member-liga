"""Divisions in vELO2 special events.

A special event with ``divisionRating == "velo2"`` groups the ten ZwiftRacing vELO2
categories into divisions, stored on the event as::

    divisions: [{"name": "A", "velo2Categories": ["Diamond", "Ruby"]}, ...]

Groups are contiguous and run top to bottom; together they cover all ten
categories exactly once. Without a stored grouping every category is its own
division, A (Diamond) … J (Copper).

Names always follow position: the first group is A, the next B, and so on. The
races keep fixed Zwift pens A–J (two Zwift events, A–E and F–J), so merging
groups only shifts names up and leaves the lowest pens empty. Merging I and J
gives a division I = Bronze + Copper, and pen J stays empty.

A rider's *base* division follows their vELO2 category. A rider may choose a
higher division than their base for the whole event; that choice is stored at
``stageRaces/{eventId}/riderDivisions/{zwiftId}`` and locks when the event's
first race starts. The choice is kept as a vELO2 category (the lowest one in the
chosen division), because letters move when divisions are merged or split; the
letter is worked out from the current grouping. ``divisionsConfirmed`` says whether the grouping is final:
until then race cards show the division as "TBD".
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Iterable

from services.results.special_races import (
    VELO2_CATEGORY_ORDER,
    division_name,
    event_division_rating,
    is_special_event,
    velo2_category,
    DIVISION_RATING_VELO2,
)

logger = logging.getLogger(__name__)

CHOICES_SUBCOLLECTION = "riderDivisions"


class DivisionConfigError(ValueError):
    """The posted division grouping is not valid."""


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------

def default_divisions() -> list[dict[str, Any]]:
    """One division per vELO2 category: A = Diamond … J = Copper."""
    return [
        {"name": division_name(i + 1), "velo2Categories": [cat]}
        for i, cat in enumerate(VELO2_CATEGORY_ORDER)
    ]


def _canonical_category(name: Any) -> str | None:
    text = str(name or "").strip().title()
    return text if text in VELO2_CATEGORY_ORDER else None


def validate_divisions(raw: Any) -> list[dict[str, Any]]:
    """Clean a posted grouping or raise DivisionConfigError.

    Rules: at least one division; each lists vELO2 categories; read top to bottom
    they are exactly Diamond … Copper, so groups are contiguous and every category
    is in exactly one division. Names are assigned by position (A, B, …); any
    posted name is ignored.
    """
    if not isinstance(raw, list) or not raw:
        raise DivisionConfigError("Angiv mindst én division.")
    cleaned: list[dict[str, Any]] = []
    flat: list[str] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise DivisionConfigError(f"Division {i + 1} er ugyldig.")
        name = division_name(i + 1)
        cats_raw = item.get("velo2Categories")
        if not isinstance(cats_raw, list) or not cats_raw:
            raise DivisionConfigError(f"Division \"{name}\" har ingen vELO2-kategorier.")
        cats = []
        for c in cats_raw:
            canonical = _canonical_category(c)
            if not canonical:
                raise DivisionConfigError(f"Ukendt vELO2-kategori \"{c}\" i division \"{name}\".")
            cats.append(canonical)
        flat.extend(cats)
        cleaned.append({"name": name, "velo2Categories": cats})
    if flat != VELO2_CATEGORY_ORDER:
        raise DivisionConfigError(
            "Divisionerne skal dække alle vELO2-kategorier én gang, i rækkefølge fra Diamond til Copper."
        )
    return cleaned


def event_divisions(event: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The event's grouping, or the default A–J when none (or a broken one) is stored."""
    stored = (event or {}).get("divisions")
    if stored:
        try:
            return validate_divisions(stored)
        except DivisionConfigError as exc:
            logger.warning("Ignoring invalid divisions on event %s: %s", (event or {}).get("id"), exc)
    return default_divisions()


def division_names(event: dict[str, Any] | None) -> list[str]:
    return [d["name"] for d in event_divisions(event)]


def divisions_confirmed(event: dict[str, Any] | None) -> bool:
    return bool((event or {}).get("divisionsConfirmed"))


def is_velo2_special_event(event: dict[str, Any] | None) -> bool:
    return is_special_event(event) and event_division_rating(event) == DIVISION_RATING_VELO2


def division_for_category(event: dict[str, Any] | None, category: str | None) -> str | None:
    canonical = _canonical_category(category)
    if not canonical:
        return None
    for div in event_divisions(event):
        if canonical in div["velo2Categories"]:
            return div["name"]
    return None


# ---------------------------------------------------------------------------
# A rider's division
# ---------------------------------------------------------------------------

def base_division(user: dict[str, Any] | None, event: dict[str, Any] | None) -> str | None:
    """Division from the rider's vELO2 category alone."""
    return division_for_category(event, velo2_category(user))


def division_options(event: dict[str, Any] | None, base: str | None) -> list[str]:
    """Divisions a rider may race in: their base division and every higher one, top first."""
    names = division_names(event)
    if not base or base not in names:
        return []
    return names[: names.index(base) + 1]


def effective_division(
    user: dict[str, Any] | None,
    event: dict[str, Any] | None,
    choice: str | None = None,
) -> str | None:
    """Base division, or the rider's chosen higher division when that choice is still valid."""
    base = base_division(user, event)
    if not base:
        return None
    if choice and choice in division_options(event, base):
        return choice
    return base


def chosen_category(event: dict[str, Any] | None, choice: dict[str, Any] | None) -> str | None:
    """The vELO2 category a stored choice stands for.

    Choices without ``velo2Category`` only have the division letter; it is read against the
    current grouping.
    """
    stored = _canonical_category((choice or {}).get("velo2Category"))
    if stored:
        return stored
    return lowest_category(event, (choice or {}).get("division"))


def lowest_category(event: dict[str, Any] | None, division: Any) -> str | None:
    """The lowest vELO2 category in a division, or None when there is no such division."""
    for div in event_divisions(event):
        if div["name"] == division:
            return div["velo2Categories"][-1]
    return None


# ---------------------------------------------------------------------------
# Firestore helpers
# ---------------------------------------------------------------------------

def load_event(db, event_id: str) -> dict[str, Any] | None:
    if not db or not event_id:
        return None
    try:
        doc = db.collection("stageRaces").document(str(event_id)).get()
    except Exception as exc:
        logger.warning("Could not load special event %s: %s", event_id, exc)
        return None
    if not getattr(doc, "exists", False):
        return None
    return {**(doc.to_dict() or {}), "id": str(event_id)}


def _choices_col(db, event_id: str):
    return db.collection("stageRaces").document(str(event_id)).collection(CHOICES_SUBCOLLECTION)


def load_choice(db, event: dict[str, Any], zwift_id: str) -> str | None:
    """The rider's chosen division under the event's current grouping."""
    event_id = event.get("id")
    if not db or not event_id or not zwift_id:
        return None
    try:
        doc = _choices_col(db, event_id).document(str(zwift_id)).get()
    except Exception as exc:
        logger.warning("Could not load division choice %s/%s: %s", event_id, zwift_id, exc)
        return None
    if not getattr(doc, "exists", False):
        return None
    return division_for_category(event, chosen_category(event, doc.to_dict()))


def load_choices(db, event_id: str) -> dict[str, dict[str, Any]]:
    """All stored choices for an event: zwiftId -> stored doc."""
    if not db or not event_id:
        return {}
    try:
        docs = _choices_col(db, event_id).stream()
    except Exception as exc:
        logger.warning("Could not load division choices for %s: %s", event_id, exc)
        return {}
    out: dict[str, dict[str, Any]] = {}
    for doc in docs:
        data = doc.to_dict() or {}
        if data.get("division"):
            out[str(doc.id)] = data
    return out


def save_choice(db, event: dict[str, Any], zwift_id: str, division: str | None, *, by: str = "rider") -> None:
    ref = _choices_col(db, event["id"]).document(str(zwift_id))
    if not division:
        ref.delete()
        return
    ref.set({
        "velo2Category": lowest_category(event, division),
        "division": division,  # the letter when chosen; stale after a regroup
        "zwiftId": str(zwift_id),
        "setBy": by,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
    })


def event_races(db, event_id: str) -> list[dict[str, Any]]:
    """Races attached to the event, oldest first."""
    if not db or not event_id:
        return []
    try:
        docs = db.collection("races").where("stageRaceId", "==", str(event_id)).stream()
    except Exception as exc:
        logger.warning("Could not load races for event %s: %s", event_id, exc)
        return []
    races = [{**(d.to_dict() or {}), "id": d.id} for d in docs]
    races.sort(key=lambda r: str(r.get("date") or ""))
    return races


def event_locked(races: Iterable[dict[str, Any]], now: datetime | None = None) -> bool:
    """Division choices lock once the event's first race has started."""
    from services.race_signups import is_race_past

    return any(is_race_past(r, now) for r in races)


def chosen_categories(event: dict[str, Any] | None, choices: dict[str, dict[str, Any]]) -> dict[str, str]:
    """zwiftId -> chosen vELO2 category, from ``load_choices``."""
    found = {zid: chosen_category(event, doc) for zid, doc in choices.items()}
    return {zid: cat for zid, cat in found.items() if cat}


class SpecialDivisionContext:
    """Event + rider choices (zwiftId -> chosen vELO2 category), loaded once per batch."""

    def __init__(self, event: dict[str, Any] | None, choices: dict[str, str] | None = None):
        self.event = event
        self.choices = choices or {}

    @classmethod
    def for_race(cls, db, race_data: dict[str, Any], *, with_choices: bool = True) -> "SpecialDivisionContext":
        event_id = str(((race_data or {}).get("special") or {}).get("eventId") or "")
        event = load_event(db, event_id) if event_id else None
        choices: dict[str, str] = {}
        if with_choices and event:
            choices = chosen_categories(event, load_choices(db, event_id))
        return cls(event, choices)

    def division_for(self, user: dict[str, Any] | None) -> str | None:
        zid = str((user or {}).get("zwiftId") or "").strip()
        return effective_division(user, self.event, division_for_category(self.event, self.choices.get(zid)))


def open_velo2_special_events(db) -> list[dict[str, Any]]:
    """vELO2 special events whose results are not finalized yet."""
    if not db:
        return []
    try:
        docs = db.collection("stageRaces").where("seasonClass", "==", "special").stream()
    except Exception as exc:
        logger.warning("Could not list special events: %s", exc)
        return []
    out = []
    for doc in docs:
        event = {**(doc.to_dict() or {}), "id": doc.id}
        if is_velo2_special_event(event) and event.get("resultsPhase") != "finalized":
            out.append(event)
    return out


def rider_division_info(
    db,
    event: dict[str, Any],
    user: dict[str, Any] | None,
    *,
    races: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """What a rider sees for one event: base and current division, options and lock state."""
    zid = str((user or {}).get("zwiftId") or "").strip()
    base = base_division(user, event)
    choice = load_choice(db, event, zid) if zid else None
    races = races if races is not None else event_races(db, event["id"])
    return {
        "eventId": event["id"],
        "eventName": str(event.get("name") or ""),
        "confirmed": divisions_confirmed(event),
        "locked": event_locked(races),
        "baseDivision": base,
        "division": effective_division(user, event, choice),
        "chosenDivision": choice if choice and choice in division_options(event, base) else None,
        "options": division_options(event, base),
    }


def rider_special_divisions(db, user: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """eventId -> rider_division_info for every open vELO2 special event."""
    return {
        event["id"]: rider_division_info(db, event, user)
        for event in open_velo2_special_events(db)
    }
