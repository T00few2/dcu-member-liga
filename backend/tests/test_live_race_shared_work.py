"""Race nights: one server does the work, all servers show it."""
from __future__ import annotations

import os
import re
import sys
import inspect
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from flask import Flask

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routes import live_race  # noqa: E402
from services import shared_state  # noqa: E402
from tests.test_live_race_refresh import _doc, _setup_db  # noqa: E402

NOW = datetime(2026, 12, 16, 18, 30, tzinfo=timezone.utc)


def _remaining(started_ago=None, updated_ago=None):
    data = {"resultsAutomation": {"pollingIntervalSeconds": 30}}
    if updated_ago is not None:
        data["provisionalUpdatedAt"] = NOW - timedelta(seconds=updated_ago)
    started = NOW.timestamp() - started_ago if started_ago is not None else None
    return live_race._cooldown_remaining_seconds(data, NOW, started)[0]


def test_the_interval_runs_from_the_start_of_the_last_refresh():
    assert _remaining(started_ago=25, updated_ago=3) == 5     # took 22 s: due 30 s after it began
    assert _remaining(started_ago=31, updated_ago=9) == 0
    assert _remaining(started_ago=10, updated_ago=40) == 20   # still running
    assert _remaining(started_ago=500, updated_ago=10) == 20  # stored by an admin, not by a refresh
    assert _remaining(updated_ago=10) == 20                   # no refresh known
    assert _remaining() == 0


@pytest.fixture
def running_race(monkeypatch):
    db = _setup_db(monkeypatch, active_race_id="race-1", race_data={
        "resultsPhase": "provisional", "date": datetime.now(timezone.utc).isoformat(),
    })
    processor = MagicMock()
    monkeypatch.setattr(live_race, "ResultsProcessor", processor)
    monkeypatch.setattr(live_race, "get_zwift_service", MagicMock())
    monkeypatch.setattr(live_race, "get_zwift_game_service", MagicMock())
    monkeypatch.setattr(shared_state, "last_started", lambda *_a: None)
    released = []
    monkeypatch.setattr(shared_state, "release", lambda _db, claim: released.append(claim))
    return db, processor, released


def _refresh():
    with Flask(__name__).test_request_context("/live-race/active/results/refresh", method="POST"):
        response, status = live_race.refresh_active_race_results()
    return response.get_json()["status"], status


def test_no_refresh_while_another_server_has_it(running_race, monkeypatch):
    _db, processor, _released = running_race
    monkeypatch.setattr(shared_state, "try_claim", lambda *_a, **_k: None)
    assert _refresh() == ("skipped", 200)
    processor.assert_not_called()


def test_a_race_finalized_meanwhile_is_left_alone(running_race, monkeypatch):
    db, processor, released = running_race
    race_ref = db.collection("races").document.return_value

    def claim(*_a, **_k):
        race_ref.get.return_value = _doc("race-1", {"resultsPhase": "finalized"})
        return "claim"

    monkeypatch.setattr(shared_state, "try_claim", claim)
    assert _refresh() == ("noop", 200)
    processor.assert_not_called()
    assert released == ["claim"]


def test_a_failed_refresh_gives_the_claim_back(running_race, monkeypatch):
    _db, processor, released = running_race
    processor.return_value.process_race_results.side_effect = RuntimeError("Zwift")
    monkeypatch.setattr(shared_state, "try_claim", lambda *_a, **_k: "claim")
    assert _refresh() == ("error", 500)
    assert released == ["claim"]


def test_only_the_claiming_server_samples(monkeypatch):
    db = _setup_db(monkeypatch, active_race_id="race-1", race_data={
        "resultsPhase": "provisional", "date": datetime.now(timezone.utc).isoformat(),
    })
    assert db is live_race.db
    sample = MagicMock()
    monkeypatch.setattr(live_race.ride_stats, "sample_race", sample)
    monkeypatch.setattr(live_race, "_subgroup_context", lambda *_a: ({"sg": ["Gold"]}, {}))
    monkeypatch.setattr(live_race, "_get_registered_riders", lambda: {})
    monkeypatch.setattr(live_race, "allow", lambda *_a, **_k: True)
    for claim, samples in ((None, 0), ("claim", 1)):
        live_race._RIDE_STATS_LAST_SAMPLE.clear()
        monkeypatch.setattr(shared_state, "try_claim", lambda *_a, _c=claim, **_k: _c)
        with Flask(__name__).test_request_context("/"):
            live_race._maybe_sample_ride_stats("race-1")
        assert sample.call_count == samples


def test_registered_riders_are_small_and_found_by_every_id(monkeypatch):
    users = [
        {"registration": {"status": "complete"}, "zwiftId": 11, "zwiftUserId": "u-1",
         "connections": {"zwift": {"userId": "c-1"}}, "name": "Anna", "lastName": "Ø", "club": " DZR ",
         "ligaCategory": {"locked": True, "category": "Gold"}},
        {"registration": {"status": "pending"}, "zwiftId": 12, "name": "Not registered"},
    ]
    db = MagicMock()
    query = db.collection.return_value.select
    query.return_value.stream.return_value = [_doc(str(i), u) for i, u in enumerate(users)]
    monkeypatch.setattr(live_race, "db", db)
    monkeypatch.setattr(live_race.races_mod, "_ranking_categories", lambda: None)
    monkeypatch.setattr(shared_state, "cached", lambda _db, _key, _ttl, build: build())
    riders = live_race._get_registered_riders()
    assert set(riders) == {"11", "u-1", "c-1"}
    assert riders["c-1"] == {"ids": ["11", "u-1", "c-1"], "zwiftId": "11", "name": "Anna Ø", "club": "DZR",
                             "category": "Gold"}


def test_the_upcoming_race_reads_every_field_it_shows():
    source = inspect.getsource(live_race._serialize_race_summary)
    used = set(re.findall(r"race_data\.get\('(\w+)'", source))
    assert used == set(live_race._RACE_SUMMARY_FIELDS)
