"""Special (non-counting) events and vELO2 divisions."""
from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

for _s in (
    'firebase_admin', 'firebase_admin.credentials', 'firebase_admin.firestore',
    'firebase_admin.auth', 'google.cloud', 'google.cloud.firestore',
):
    sys.modules.setdefault(_s, MagicMock())

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from services.results.classification_standings import _race_counts
from services.results.season_points_defaults import DEFAULT_SEASON_RANK_POINTS
from services.results.special_races import (
    counting_events,
    counting_races_by_id,
    is_special_race,
    race_uses_velo2,
    special_marker,
    velo2_category,
    velo2_division,
    velo2_division_names,
)
from services.results.women_view import build_women_view
from services.zwiftracing import velo2_fields_from_payload, zwift_racing_fields_from_payload


# ---------------------------------------------------------------------------
# vELO2 parsing (shape verified against the live ZwiftRacing API)
# ---------------------------------------------------------------------------

LIVE_LIKE_PAYLOAD = {
    "race": {"current": {"rating": 1216.9}, "max30": {"rating": 1216.9}, "max90": {"rating": 1216.9}},
    "velo": {
        "race": 593.89,
        "category": {"number": 5, "name": "Amethyst"},
        "max30": {
            "rating": 598.6,
            "open": {"number": 5, "name": "Amethyst"},
            "womens": {"number": 6, "name": "Platinum"},
        },
    },
}


def test_velo2_fields_parse_live_shape():
    fields = velo2_fields_from_payload(LIVE_LIKE_PAYLOAD)
    assert fields == {
        "velo2Rating": 593.89,
        "velo2Category": "Amethyst",
        "velo2CategoryNumber": 5,
        "velo2Max30Rating": 598.6,
        "velo2Max30Category": "Amethyst",
        "velo2WomensCategory": "Platinum",
    }


def test_velo2_fields_are_none_when_velo_is_null():
    fields = velo2_fields_from_payload({"velo": None})
    assert all(value is None for value in fields.values())


def test_zwift_racing_fields_include_velo2_and_keep_legacy():
    fields = zwift_racing_fields_from_payload(LIVE_LIKE_PAYLOAD)
    assert fields["currentRating"] == 1216.9
    assert fields["velo2Rating"] == 593.89


# ---------------------------------------------------------------------------
# vELO2 division: the ten vELO2 categories, named like the series
# ---------------------------------------------------------------------------

def test_division_names_run_from_1_to_10():
    assert velo2_division_names()[0] == "1. Division"
    assert velo2_division_names()[-1] == "10. Division"
    assert len(velo2_division_names()) == 10


def test_velo2_division_prefers_max30_then_current():
    with_max30 = {"zwiftRacing": {"velo2Max30Category": "Ruby", "velo2Category": "Emerald"}}
    no_max30 = {"zwiftRacing": {"velo2Max30Category": None, "velo2Category": "Sapphire"}}
    assert velo2_category(with_max30) == "Ruby"
    assert velo2_division(with_max30) == "2. Division"
    assert velo2_division(no_max30) == "4. Division"
    assert velo2_division({"zwiftRacing": {"velo2Category": "Copper"}}) == "10. Division"


def test_velo2_division_none_without_rating():
    assert velo2_division({}) is None
    assert velo2_division({"zwiftRacing": {"velo2Category": "Unknown"}}) is None


def test_signup_category_uses_velo2_for_velo2_special_race():
    from services.race_signups import signup_category

    race = {"special": {"eventId": "e1", "divisionRating": "velo2"}}
    user = {"zwiftRacing": {"velo2Category": "Gold"}, "ligaCategory": {"category": "2. Division"}}
    assert signup_category(race, user) == "7. Division"


# ---------------------------------------------------------------------------
# Marker + filters
# ---------------------------------------------------------------------------

def test_special_marker_and_filters():
    event = {"id": "e1", "seasonClass": "special", "divisionRating": "velo2"}
    marker = special_marker(event)
    assert marker == {"eventId": "e1", "divisionRating": "velo2"}
    race = {"id": "r1", "special": marker}
    assert is_special_race(race)
    assert race_uses_velo2(race)
    assert not race_uses_velo2({"special": {"eventId": "e1", "divisionRating": "league"}})
    assert counting_races_by_id({"r1": race, "r2": {"id": "r2"}}) == {"r2": {"id": "r2"}}
    assert counting_events([event, {"id": "e2", "seasonClass": "monument"}]) == [
        {"id": "e2", "seasonClass": "monument"}
    ]


def test_route_marker_update_sets_and_clears():
    from routes.admin_stage_races import _race_special_update

    assert _race_special_update({"id": "e1", "seasonClass": "special"}) == {
        "special": {"eventId": "e1", "divisionRating": "league"}
    }
    cleared = _race_special_update({"id": "e2", "seasonClass": "tour"})
    assert set(cleared) == {"special"}  # value is firestore.DELETE_FIELD


def test_special_race_never_counts_for_classifications():
    race = {
        "stageRaceId": "e1",
        "resultsPhase": "finalized",
        "results": {"A": []},
        "special": {"eventId": "e1", "divisionRating": "velo2"},
    }
    assert not _race_counts(race, season_mode=True, stage_race_ids={"e1"})
    assert not _race_counts(race, season_mode=False, stage_race_ids=set())


# ---------------------------------------------------------------------------
# Season standings ignore special events; their own GC still works
# ---------------------------------------------------------------------------

def _rider(zid: str, name: str, finish: int) -> dict:
    return {"zwiftId": zid, "name": name, "finishTime": finish}


def _season_race() -> dict:
    return {
        "id": "season-race",
        "date": "2026-06-01T18:00:00Z",
        "resultsPhase": "finalized",
        "stageRaceId": "monument",
        "type": "scratch",
        "results": {"1. Division": [_rider("a", "Anna", 1000), _rider("b", "Bo", 2000)]},
    }


def _special_race(race_id: str, first: str, second: str) -> dict:
    return {
        "id": race_id,
        "date": "2026-12-31T18:00:00Z",
        "resultsPhase": "finalized",
        "stageRaceId": "nytaar",
        "type": "scratch",
        "special": {"eventId": "nytaar", "divisionRating": "velo2"},
        "results": {"4. Division": [_rider(first, first.upper(), 1000), _rider(second, second.upper(), 2000)]},
    }


class _FakeDoc:
    def __init__(self, doc_id: str, data: dict | None):
        self.id = doc_id
        self._data = data
        self.exists = data is not None
        self.reference = MagicMock()

    def to_dict(self):
        return dict(self._data or {})


class _FakeCollection:
    def __init__(self, docs: dict[str, dict]):
        self._docs = docs

    def stream(self):
        return iter([_FakeDoc(i, d) for i, d in self._docs.items()])

    def document(self, doc_id):
        ref = MagicMock()
        ref.get.return_value = _FakeDoc(doc_id, self._docs.get(doc_id))
        return ref


class _FakeDb:
    def __init__(self, collections: dict[str, dict[str, dict]]):
        self._collections = collections

    def collection(self, name):
        return _FakeCollection(self._collections.get(name, {}))


def test_season_standings_ignore_special_event():
    from services.results_processor import ResultsProcessor

    settings = {
        "finishPoints": [20, 10],
        "leagueRankPoints": [100, 94],
        "seasonRankPoints": DEFAULT_SEASON_RANK_POINTS,
    }
    monument = {
        "name": "DBM", "seasonClass": "monument", "resultsPhase": "finalized", "bestRacesCount": 1,
        "standings": {"1. Division": [
            {"zwiftId": "a", "name": "Anna", "totalPoints": 100},
            {"zwiftId": "b", "name": "Bo", "totalPoints": 94},
        ]},
    }
    special = {
        "name": "Nytårsspecial", "seasonClass": "special", "divisionRating": "velo2",
        "resultsPhase": "finalized", "bestRacesCount": 2,
        "standings": {"4. Division": [{"zwiftId": "x", "name": "X", "totalPoints": 200}]},
    }
    db = _FakeDb({
        "league": {"settings": settings},
        "races": {
            "season-race": _season_race(),
            "s1": _special_race("s1", "x", "y"),
            "s2": _special_race("s2", "y", "x"),
        },
        "stageRaces": {"monument": monument, "nytaar": special},
    })
    rp = ResultsProcessor(db, MagicMock(), MagicMock())
    standings = rp.calculate_league_standings()

    assert set(standings) == {"1. Division"}
    riders = {row["zwiftId"] for rows in standings.values() for row in rows}
    assert riders == {"a", "b"}
    for rows in standings.values():
        for row in rows:
            assert all(line.get("stageRaceId") != "nytaar" for line in row["results"])


def test_special_event_gc_sums_league_rank_points():
    from services.results.stage_race_ops import calculate_event_gc

    gc = calculate_event_gc(
        {"finishPoints": [20, 10], "leagueRankPoints": [100, 94]},
        [_special_race("s1", "x", "y"), _special_race("s2", "x", "y")],
        2,
    )
    rows = gc["4. Division"]
    assert [row["zwiftId"] for row in rows] == ["x", "y"]
    assert rows[0]["totalPoints"] == 200
    assert rows[1]["totalPoints"] == 188


def test_women_view_keeps_special_out_of_season_but_has_its_gc():
    settings = {
        "finishPoints": [20, 10],
        "leagueRankPoints": [100, 94],
        "seasonRankPoints": DEFAULT_SEASON_RANK_POINTS,
    }
    races = {
        "season-race": _season_race(),
        "s1": _special_race("s1", "x", "w"),
        "s2": _special_race("s2", "w", "x"),
    }
    events = [
        {"id": "monument", "name": "DBM", "seasonClass": "monument", "resultsPhase": "finalized",
         "bestRacesCount": 1, "standings": {}},
        {"id": "nytaar", "name": "Nytårsspecial", "seasonClass": "special", "divisionRating": "velo2",
         "resultsPhase": "finalized", "bestRacesCount": 2, "standings": {}},
    ]
    view = build_women_view(races, events, settings, {"b", "w"})

    season_riders = {row["zwiftId"] for rows in view["standings"].values() for row in rows}
    assert season_riders == {"b"}

    special_gc = next(e for e in view["events"] if e["id"] == "nytaar")["standings"]
    assert [row["zwiftId"] for row in special_gc["4. Division"]] == ["w"]
    assert special_gc["4. Division"][0]["totalPoints"] == 200


# ---------------------------------------------------------------------------
# Signups taken under the other division rating are not trusted
# ---------------------------------------------------------------------------

def test_signup_division_stale_both_ways():
    from services.results.special_races import signup_division_stale

    legacy = {"ligaCategory": "3. Division"}  # no marker: taken under league divisions
    velo2_signup = {"ligaCategory": "5. Division", "divisionRating": "velo2"}
    league_signup = {"ligaCategory": "3. Division", "divisionRating": "league"}
    assert signup_division_stale(legacy, velo2=True)
    assert signup_division_stale(league_signup, velo2=True)
    assert not signup_division_stale(velo2_signup, velo2=True)
    assert signup_division_stale(velo2_signup, velo2=False)
    assert not signup_division_stale(legacy, velo2=False)


def test_velo2_results_ignore_league_era_signup():
    from services.results_processor import ResultsProcessor

    signups = {
        "early": {"zwiftId": "early", "status": "registered", "ligaCategory": "3. Division"},
        "late": {"zwiftId": "late", "status": "registered", "ligaCategory": "5. Division",
                 "divisionRating": "velo2"},
    }

    class _Signups:
        def stream(self):
            return iter([_FakeDoc(k, v) for k, v in signups.items()])

    db = MagicMock()
    db.collection.return_value.document.return_value.collection.return_value = _Signups()
    rp = ResultsProcessor(db, MagicMock(), MagicMock())
    rp._division_velo2 = True
    assert rp._load_signup_categories("r1") == {"late": "5. Division"}
    rp._division_velo2 = False
    assert rp._load_signup_categories("r1") == {"early": "3. Division"}


def test_signup_doc_records_division_rating():
    from services.race_signups import signup_division_rating

    assert signup_division_rating({"special": {"eventId": "e", "divisionRating": "velo2"}}) == "velo2"
    assert signup_division_rating({}) == "league"


def test_refresh_signup_division_writes_only_when_changed(monkeypatch):
    import services.race_signups as rs

    writes = []
    monkeypatch.setattr(rs, "_write_signup", lambda race_id, zid, payload: writes.append((zid, payload)))
    velo2_race = {"special": {"eventId": "e", "divisionRating": "velo2"}}

    # League-era signup already in the right pen: rating and division get updated.
    rs._refresh_signup_division("r1", "z1", {"ligaCategory": "3. Division"}, "5. Division", velo2_race)
    assert writes == [("z1", {"ligaCategory": "5. Division", "divisionRating": "velo2"})]

    # Already current: no write.
    writes.clear()
    rs._refresh_signup_division(
        "r1", "z1", {"ligaCategory": "5. Division", "divisionRating": "velo2"}, "5. Division", velo2_race,
    )
    assert writes == []
