"""Tests for Frontsvin / Hjulslikker / Wattmonster ride stats."""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

import pytest
from flask import Flask

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routes import live_race  # noqa: E402
from services import ride_stats as rs  # noqa: E402
from services.results.zwift_fetcher import ZwiftFetcher  # noqa: E402

T0 = 1_780_000_000_000  # epoch ms


def _row(uid: str, dist: float, *, draft: float = 0, power: float = 250, as_of: int = T0, speed: int = 40_000_000):
    return {
        "userId": uid,
        "asOf": as_of,
        "totalDistanceInMeters": dist,
        "draftSavings": draft,
        "powerOutputInWatts": power,
        "speedInMillimetersPerHour": speed,
    }


REGISTERED = {
    "u1": {"zwiftId": "1", "firstName": "Anna"},
    "u2": {"zwiftId": "2", "firstName": "Bo"},
    "u3": {"zwiftId": "3", "firstName": "Carl"},
    "u4": {"zwiftId": "4", "firstName": "Dina"},
}


def test_as_of_seconds_accepts_ms_and_s() -> None:
    assert rs.as_of_seconds(T0) == T0 / 1000
    assert rs.as_of_seconds(1_780_000_000) == 1_780_000_000
    assert rs.as_of_seconds(0) is None
    assert rs.as_of_seconds(42) is None


def test_as_of_seconds_converts_zwift_world_time() -> None:
    # Live sample from event 5781592: world time 381966411 ~ Unix 1795982485.
    assert rs.as_of_seconds(381_966_411) == pytest.approx(1_795_982_485.397)
    assert rs.as_of_seconds(381_966_411_000) == pytest.approx(1_795_982_485.397)


def test_world_time_samples_count_after_unix_start() -> None:
    riders: dict = {}
    start_s = 1_795_982_400.0  # eventSubgroupStart, Unix
    rows = lambda t: [_row(u, 1000 + i, draft=80, as_of=t) for i, u in enumerate(("u1", "u2", "u3"))]  # noqa: E731
    for t in (381_966_411, 381_966_416):
        rs.fold_sample(riders, rows(t), subgroup_id="sg1", registered=REGISTERED, now_s=0, start_s=start_s)
    assert riders["u2"]["sampledSec"] == pytest.approx(5)
    assert riders["u2"]["draftJ"] == pytest.approx(400)


def test_group_sizes_splits_on_gap() -> None:
    rows = [_row("a", 1000), _row("b", 1030), _row("c", 1070), _row("d", 1500)]
    assert rs.group_sizes(rows) == {"a": 3, "b": 3, "c": 3, "d": 1}


def _fold(riders, rows):
    return rs.fold_sample(riders, rows, subgroup_id="sg1", registered=REGISTERED, now_s=0, name_for=lambda p: p["firstName"])


def test_fold_sample_integrates_draft_and_front_time() -> None:
    riders: dict = {}
    group = lambda t: [  # noqa: E731
        _row("u1", 1000, draft=0, power=320, as_of=t),     # pulling
        _row("u2", 1005, draft=80, power=200, as_of=t),    # in the wheels
        _row("u3", 1010, draft=60, power=210, as_of=t),
        _row("u4", 5000, draft=0, power=280, as_of=t),     # solo off the front
    ]
    _fold(riders, group(T0))  # baseline only
    assert riders["u1"]["sampledSec"] == 0
    _fold(riders, group(T0 + 3000))

    assert riders["u1"]["frontSec"] == 3
    assert riders["u1"]["frontJ"] == 320 * 3
    assert riders["u2"]["draftJ"] == 80 * 3
    assert riders["u2"]["frontSec"] == 0
    # Solo rider has no draft but is not in a group: no front time.
    assert riders["u4"]["frontSec"] == 0
    assert riders["u4"]["groupSec"] == 0
    assert riders["u4"]["sampledSec"] == 3
    assert riders["u1"]["name"] == "Anna"


def test_fold_sample_skips_repeated_snapshot_and_long_gaps() -> None:
    riders: dict = {}
    rows = [_row("u1", 1000, as_of=T0), _row("u2", 1001, as_of=T0), _row("u3", 1002, as_of=T0)]
    _fold(riders, rows)
    assert _fold(riders, rows) == 0  # same asOf: nothing new

    later = [_row(r["userId"], 1500, as_of=T0 + 60_000) for r in rows]
    _fold(riders, later)  # 60 s gap: not integrated
    assert riders["u1"]["sampledSec"] == 0
    assert riders["u1"]["lastAsOf"] == (T0 + 60_000) / 1000


def test_fold_sample_ignores_standing_riders_and_unregistered() -> None:
    riders: dict = {}
    pens = lambda t: [_row(u, 0, speed=0, as_of=t) for u in ("u1", "u2", "u3", "x9")]  # noqa: E731
    _fold(riders, pens(T0))
    _fold(riders, pens(T0 + 3000))
    assert riders["u1"]["frontSec"] == 0
    assert "x9" not in riders


def _stats_doc() -> dict:
    return {
        "updatedAt": "2026-11-29T19:30:00+00:00",
        "sampleCount": 10,
        "subgroupCategories": {"sg1": ["Diamond"], "sg2": ["Ruby", "Emerald"]},
        "riders": {
            "u1": {"zwiftId": "1", "name": "Anna", "subgroupId": "sg1", "sampledSec": 600, "draftJ": 12000, "powerJ": 180000, "groupSec": 500, "frontSec": 240, "frontJ": 76800},
            "u2": {"zwiftId": "2", "name": "Bo", "subgroupId": "sg1", "sampledSec": 600, "draftJ": 48000, "powerJ": 120000, "groupSec": 580, "frontSec": 30, "frontJ": 6000},
            "u3": {"zwiftId": "3", "name": "Carl", "subgroupId": "sg2", "sampledSec": 600, "draftJ": 30000, "powerJ": 120000, "groupSec": 500, "frontSec": 100, "frontJ": 20000},
            "u4": {"zwiftId": "4", "name": "Dina", "subgroupId": "sg1", "sampledSec": 600, "draftJ": 90000, "powerJ": 120000, "groupSec": 580, "frontSec": 0, "frontJ": 0},
        },
    }


RACE = {
    "results": {
        "Diamond": [
            {"zwiftId": "1", "name": "Anna R", "avgWatts": 290, "powerType": "POWER_METER", "finishTime": 3_600_000, "raceStatus": "FIN"},
            {"zwiftId": "2", "name": "Bo R", "avgWatts": 350, "powerType": "VIRTUAL_POWER", "finishTime": 3_590_000, "raceStatus": "FIN"},
            {"zwiftId": "4", "name": "Dina R", "avgWatts": 310, "disqualified": True, "finishTime": 3_610_000},
            {"zwiftId": "5", "name": "Erik R", "avgWatts": 300, "powerType": "SMART_TRAINER", "finishTime": 3_620_000},
            {"zwiftId": "6", "name": "Frida R", "avgWatts": 420, "powerType": "POWER_METER", "finishTime": 0, "raceStatus": "DNF"},
        ]
    }
}


def test_build_ride_stats_badges_per_category() -> None:
    out = rs.build_ride_stats("race-1", RACE, _stats_doc())
    diamond = out["categories"]["Diamond"]
    badges = diamond["badges"]
    assert badges["hjulslikker"] == {"zwiftId": "2", "name": "Bo R", "value": 48.0}  # DQ'd Dina skipped
    assert badges["frontsvin"] == {"zwiftId": "1", "name": "Anna R", "value": 240}
    # Bo has virtual power, Dina is DQ'd, Frida did not finish -> Erik wins.
    assert badges["wattmonster"] == {"zwiftId": "5", "name": "Erik R", "value": 300}
    erik = next(r for r in diamond["riders"] if r["zwiftId"] == "5")
    assert erik["kjSaved"] == 0.0
    anna = next(r for r in diamond["riders"] if r["zwiftId"] == "1")
    assert anna["liveAvgWatts"] == 300
    assert anna["avgDraftW"] == 20
    # Carl's subgroup holds two categories and he has no result row yet.
    assert [r["zwiftId"] for r in out["uncategorized"]] == ["3"]
    assert out["hasDraftData"] is True


def test_build_ride_stats_hides_stream_riders_and_handles_empty() -> None:
    out = rs.build_ride_stats("race-1", RACE, _stats_doc(), hide_ids={"U2", "5"})
    ids = {r["zwiftId"] for r in out["categories"]["Diamond"]["riders"]}
    assert "2" not in ids and "5" not in ids

    empty = rs.build_ride_stats("race-1", {}, None)
    assert empty == {
        "raceId": "race-1",
        "updatedAt": None,
        "sampleCount": 0,
        "hasDraftData": False,
        "categories": {},
        "uncategorized": [],
    }


def test_resolve_subgroup_categories_groups_single_mode() -> None:
    race = {"eventMode": "single", "singleModeCategories": [{"category": "A"}, {"category": "B"}]}
    mapping = rs.resolve_subgroup_categories(race, lambda _d, _c: ("sg", None))
    assert mapping == {"sg": ["A", "B"]}


def test_fetcher_stores_avg_watts_and_power_type() -> None:
    zwift = MagicMock()
    zwift.get_subgroup_race_results.return_value = {
        "entries": [
            {
                "userId": "u1",
                "activityData": {"durationInMilliseconds": 3_600_000, "activityId": "a1"},
                "sensorData": {"avgWatts": 287.6, "powerType": "POWER_METER"},
            },
            {"userId": "u2", "activityData": {"durationInMilliseconds": 3_700_000}},
        ]
    }
    fetcher = ZwiftFetcher(zwift)
    rows = fetcher._finishers_from_official_race_results(
        "sg1", {"u1": {"zwiftId": "1", "name": "A"}, "u2": {"zwiftId": "2", "name": "B"}}
    )
    assert rows[0]["avgWatts"] == 288
    assert rows[0]["powerType"] == "POWER_METER"
    assert "avgWatts" not in rows[1]


@pytest.fixture
def app() -> Flask:
    return Flask(__name__)


def test_ride_stats_route_returns_built_payload(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    live_race._RIDE_STATS_CACHE.clear()
    db = MagicMock()

    def _doc(data):
        d = MagicMock()
        d.exists = True
        d.to_dict.return_value = data
        return d

    def _collection(name):
        col = MagicMock()
        if name == "races":
            col.document.return_value.get.return_value = _doc(RACE)
        elif name == rs.COLLECTION:
            col.document.return_value.get.return_value = _doc(_stats_doc())
        return col

    db.collection.side_effect = _collection
    monkeypatch.setattr(live_race, "db", db)
    monkeypatch.setattr(live_race, "stream_rider_hide_ids", lambda _rid: set())
    sampled = []
    monkeypatch.setattr(live_race, "_maybe_sample_ride_stats", lambda rid: sampled.append(rid))

    with app.test_request_context("/races/race-1/ride-stats"):
        response, status = live_race.get_race_ride_stats("race-1")
    assert status == 200
    assert response.get_json()["categories"]["Diamond"]["badges"]["frontsvin"]["zwiftId"] == "1"
    assert sampled == []

    live_race._RIDE_STATS_CACHE.clear()
    with app.test_request_context("/races/race-1/ride-stats?live=1"):
        live_race.get_race_ride_stats("race-1")
    assert sampled == ["race-1"]


def test_sample_race_folds_rows_and_respects_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    import google.cloud.firestore as gcf

    monkeypatch.setattr(gcf, "transactional", lambda fn: fn, raising=False)
    stored: dict = {}

    def _snap():
        s = MagicMock()
        s.exists = bool(stored)
        s.to_dict.return_value = dict(stored)
        return s

    ref = MagicMock()
    ref.get.side_effect = lambda transaction=None: _snap()
    db = MagicMock()
    db.collection.return_value.document.return_value = ref
    txn = MagicMock()
    txn.set.side_effect = lambda _ref, data: (stored.clear(), stored.update(data))
    db.transaction.return_value = txn

    fetched: list[str] = []
    t = {"ms": T0}

    def fetch(sg):
        fetched.append(sg)
        return [_row(u, 1000 + i, draft=50 * i, as_of=t["ms"]) for i, u in enumerate(("u1", "u2", "u3"))]

    kwargs = dict(subgroup_categories={"sg1": ["Diamond"]}, fetch_rows=fetch, registered=REGISTERED, name_for=lambda p: None)
    assert rs.sample_race(db, "race-1", now_s=1000.0, **kwargs) is True
    t["ms"] += 3000
    # Too soon after the previous sample: no Zwift call, nothing written.
    assert rs.sample_race(db, "race-1", now_s=1001.0, **kwargs) is False
    assert fetched == ["sg1"]
    assert rs.sample_race(db, "race-1", now_s=1003.0, **kwargs) is True

    assert stored["sampleCount"] == 2
    assert stored["subgroupCategories"] == {"sg1": ["Diamond"]}
    assert stored["riders"]["u1"]["frontSec"] == 3.0
    assert stored["riders"]["u3"]["draftJ"] == 300.0


def test_fold_sample_counts_only_from_start_until_finish() -> None:
    riders: dict = {}
    start_s = (T0 + 3000) / 1000
    group = lambda t: [_row(u, 1000 + i, draft=0, power=300, as_of=t) for i, u in enumerate(("u1", "u2", "u3"))]  # noqa: E731

    def fold(t, finished=frozenset()):
        rs.fold_sample(riders, group(t), subgroup_id="sg1", registered=REGISTERED, now_s=0, start_s=start_s, finished=finished)

    fold(T0)              # pen roll-out, baseline
    fold(T0 + 3000)       # exactly at the start: still nothing counted
    assert riders["u1"]["frontSec"] == 0
    fold(T0 + 6000)
    assert riders["u1"]["frontSec"] == 3
    fold(T0 + 9000, finished={"u1", "3"})  # u1 by userId, u3 by zwiftId
    assert riders["u1"]["frontSec"] == 3 and riders["u1"]["finished"] is True
    assert riders["u3"]["frontSec"] == 3
    assert riders["u2"]["frontSec"] == 6
    fold(T0 + 12000)      # finished stays frozen
    assert riders["u1"]["frontSec"] == 3


def test_fold_sample_start_cuts_interval_that_straddles_start() -> None:
    riders: dict = {}
    rows = lambda t: [_row(u, 1000 + i, as_of=t) for i, u in enumerate(("u1", "u2", "u3"))]  # noqa: E731
    start_s = (T0 + 2000) / 1000
    for t in (T0, T0 + 3000):
        rs.fold_sample(riders, rows(t), subgroup_id="sg1", registered=REGISTERED, now_s=0, start_s=start_s)
    assert riders["u1"]["sampledSec"] == 1


def test_shared_subgroup_uses_profile_category() -> None:
    doc = _stats_doc()
    doc["riders"]["u3"]["profileCategory"] = "Emerald"
    out = rs.build_ride_stats("race-1", {}, doc)
    assert [r["zwiftId"] for r in out["categories"]["Emerald"]["riders"]] == ["3"]
    assert out["uncategorized"] == []
    # A profile division outside the subgroup is not trusted.
    doc["riders"]["u3"]["profileCategory"] = "Diamond"
    out = rs.build_ride_stats("race-1", {}, doc)
    assert [r["zwiftId"] for r in out["uncategorized"]] == ["3"]


def test_finished_ids_from_results() -> None:
    assert rs.finished_ids_from_results(RACE) == {"1", "2", "4", "5"}


def test_sample_race_skips_zwift_calls_well_before_start(monkeypatch: pytest.MonkeyPatch) -> None:
    import google.cloud.firestore as gcf

    monkeypatch.setattr(gcf, "transactional", lambda fn: fn, raising=False)
    ref = MagicMock()
    snap = MagicMock()
    snap.exists = False
    ref.get.return_value = snap
    db = MagicMock()
    db.collection.return_value.document.return_value = ref
    fetched: list[str] = []
    rs.sample_race(
        db,
        "race-1",
        subgroup_categories={"sg1": ["A"]},
        fetch_rows=lambda sg: fetched.append(sg) or [],
        registered=REGISTERED,
        name_for=lambda p: None,
        subgroup_starts={"sg1": 10_000.0},
        now_s=1_000.0,
    )
    assert fetched == []


def test_subgroup_starts_from_event_info_with_race_date_fallback() -> None:
    race = {
        "eventMode": "multi",
        "date": "2026-11-29T19:00:00+00:00",
        "eventConfiguration": [
            {"customCategory": "A", "eventId": "e1"},
            {"customCategory": "B", "subgroupId": "sgB"},
        ],
    }
    zwift = MagicMock()
    zwift.get_public_event_info.return_value = {
        "eventSubgroups": [{"id": "sgA", "eventSubgroupStart": "2026-11-29T19:05:00Z"}]
    }
    starts = live_race._subgroup_starts(race, {"sgA": ["A"], "sgB": ["B"]}, zwift)
    from datetime import datetime, timezone

    assert starts["sgA"] == datetime(2026, 11, 29, 19, 5, tzinfo=timezone.utc).timestamp()
    assert starts["sgB"] == datetime(2026, 11, 29, 19, 0, tzinfo=timezone.utc).timestamp()
