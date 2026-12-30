"""Every rider's results, one season at a time, for the rider profile page.

Results are stored per race. This turns a season's races, events and standings into one
entry per rider, with the same positions and points as the results page shows.
"""
from __future__ import annotations

from typing import Any, Iterable

from services.results.constants import RACE_STATUS_XFER
from services.results.special_races import is_special_event, is_special_race
from services.results.stage_race_ops import ONE_DAY_CLASSES

DocMap = dict[str, dict[str, Any]]


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value)


def _is_credit(row: dict[str, Any]) -> bool:
    """A last-place credit given when a rider changes division: not a race they rode there."""
    return str(row.get("raceStatus") or "").upper() == RACE_STATUS_XFER or row.get("categoryTransfer") is True


def _date(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def _rows(standings: Any) -> Iterable[tuple[str, list[dict[str, Any]]]]:
    """(division, riders with most points first) for a standings map."""
    if not isinstance(standings, dict):
        return
    for category, riders in standings.items():
        if isinstance(riders, list):
            valid = [r for r in riders if isinstance(r, dict) and r.get("zwiftId")]
            yield str(category), sorted(valid, key=lambda r: -_int(r.get("totalPoints")))


def _placings(standings: Any) -> dict[str, list[dict[str, Any]]]:
    """zwiftId -> the rider's place in each division they have points in."""
    placings: dict[str, list[dict[str, Any]]] = {}
    for category, riders in _rows(standings):
        for index, rider in enumerate(riders):
            placings.setdefault(str(rider["zwiftId"]), []).append({
                "category": category,
                "position": index + 1,
                "riderCount": len(riders),
                "points": _int(rider.get("totalPoints")),
            })
    return placings


def _points_index(standings: Any) -> dict[tuple[str, str, str], int]:
    """(division, zwiftId, "race:<id>" or "gc:<event id>") -> points given for it."""
    index: dict[tuple[str, str, str], int] = {}
    for category, riders in _rows(standings):
        for rider in riders:
            for line in rider.get("results") or []:
                if not isinstance(line, dict):
                    continue
                if line.get("source") == "gc":
                    key = f"gc:{line.get('stageRaceId')}"
                else:
                    key = f"race:{line.get('raceId')}"
                index[(category, str(rider["zwiftId"]), key)] = _int(line.get("points"))
    return index


def build_season(races: DocMap, events: DocMap, standings: Any) -> DocMap:
    """zwiftId -> {name, club, results, events, standings} for one season."""
    riders: DocMap = {}
    season_points = _points_index(standings)

    def entry(zwift_id: str) -> dict[str, Any]:
        return riders.setdefault(
            zwift_id, {"name": "", "club": "", "results": [], "events": [], "standings": []},
        )

    ordered = sorted(races.items(), key=lambda item: _date(item[1].get("date")), reverse=True)
    for race_id, race in ordered:
        event_id = str(race.get("stageRaceId") or "")
        event = events.get(event_id) or {}
        special = is_special_race(race) or is_special_event(event)
        one_day = event.get("seasonClass") in ONE_DAY_CLASSES
        declassified = {str(z) for z in race.get("manualDeclassifications") or []}
        results = race.get("results")
        for category, rows in (results.items() if isinstance(results, dict) else ()):
            rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
            starters = sum(not _is_credit(r) for r in rows)
            for index, row in enumerate(rows):
                zwift_id = str(row.get("zwiftId") or "").strip()
                if not zwift_id or _is_credit(row):
                    continue
                rider = entry(zwift_id)
                # Newest race first, so the first name and club seen are the latest.
                rider["name"] = rider["name"] or str(row.get("name") or "")
                rider["club"] = rider["club"] or str(row.get("club") or "")
                finish_time = _int(row.get("finishTime"))
                points = None
                if not special:
                    points = season_points.get((category, zwift_id, f"race:{race_id}"))
                    if points is None and one_day:
                        # A one-day race gives its season points through its event.
                        points = season_points.get((category, zwift_id, f"gc:{event_id}"))
                rider["results"].append({
                    "raceId": race_id,
                    "raceName": str(race.get("name") or ""),
                    "date": _date(race.get("date")),
                    "eventId": event_id or None,
                    "eventName": event.get("name"),
                    "seasonClass": "special" if special else event.get("seasonClass"),
                    "stageIndex": race.get("stageIndex"),
                    "category": str(category),
                    "position": index + 1 if finish_time > 0 else None,
                    "riderCount": starters,
                    "finishTime": finish_time,
                    "racePoints": _int(row.get("totalPoints")),
                    "seasonPoints": points,
                    "declassified": row.get("declassified") is True or zwift_id in declassified,
                })

    # Overall result of tours and special events. A one-day event is the race itself.
    for event_id, event in events.items():
        if event.get("seasonClass") in ONE_DAY_CLASSES:
            continue
        for zwift_id, placings in _placings(event.get("standings")).items():
            for placing in placings:
                entry(zwift_id)["events"].append({
                    **placing,
                    "eventId": event_id,
                    "eventName": str(event.get("name") or ""),
                    "seasonClass": event.get("seasonClass"),
                    "seasonPoints": season_points.get((placing["category"], zwift_id, f"gc:{event_id}")),
                })

    for zwift_id, placings in _placings(standings).items():
        entry(zwift_id)["standings"] = placings
    for _category, rows in _rows(standings):
        for row in rows:
            rider = riders[str(row["zwiftId"])]
            rider["name"] = rider["name"] or str(row.get("name") or "")
    return riders


def _main_placing(placings: list[dict[str, Any]], category: str | None) -> dict[str, Any] | None:
    """The placing in the rider's own division, otherwise the one with most points."""
    own = [p for p in placings if p["category"] == category]
    return max(own or placings, key=lambda p: p["points"], default=None)


def rider_season(rider: dict[str, Any], category: str | None = None) -> dict[str, Any]:
    """One rider's season, with a single placing per table.

    A rider who changed division stands in both; `category` is the one they race in now.
    """
    by_event: dict[str, list[dict[str, Any]]] = {}
    for placing in rider["events"]:
        by_event.setdefault(placing["eventId"], []).append(placing)
    return {
        "standing": _main_placing(rider["standings"], category),
        "events": [_main_placing(placings, category) for placings in by_event.values()],
        "results": rider["results"],
    }


def _docs(collection: Any) -> DocMap:
    return {doc.id: doc.to_dict() or {} for doc in collection.stream()}


def load_current_season(db: Any) -> DocMap:
    standings = db.collection("league").document("standings").get()
    return build_season(
        _docs(db.collection("races")),
        _docs(db.collection("stageRaces")),
        (standings.to_dict() or {}).get("standings") if standings.exists else {},
    )


def list_archived_seasons(db: Any) -> list[tuple[str, str]]:
    """(id, name) of each archived season, newest first."""
    docs = [(doc.id, doc.to_dict() or {}) for doc in db.collection("archives").select(["name", "archivedAt"]).stream()]
    docs.sort(key=lambda item: _date(item[1].get("archivedAt")), reverse=True)
    return [(archive_id, str(data.get("name") or "")) for archive_id, data in docs]


def load_archived_season(db: Any, archive_id: str) -> DocMap:
    ref = db.collection("archives").document(archive_id)
    return build_season(
        _docs(ref.collection("races")),
        _docs(ref.collection("stageRaces")),
        (ref.get().to_dict() or {}).get("standings"),
    )
