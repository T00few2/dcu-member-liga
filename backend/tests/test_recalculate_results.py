"""Recalculate stored results after DQ/DC/EX changes, without fetching from Zwift."""
from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

from flask import Flask
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from authz import AuthzError  # noqa: E402
from routes import races  # noqa: E402
from services import results_processor as rp  # noqa: E402
from services.results.errors import RaceNotFoundError, ResultsProcessingError  # noqa: E402

SETTINGS = {"finishPoints": [10, 8, 6], "sprintPoints": [3, 2, 1]}


def _rider(zid: str, finish: int, sprint_at: int) -> dict:
    return {
        "zwiftId": zid,
        "name": f"Rider {zid}",
        "finishTime": finish,
        "sprintData": {"s_1": {"worldTime": sprint_at, "time": 1}},
        "sprintDetails": {"s_1": 3},
    }


def _processor(monkeypatch: pytest.MonkeyPatch, race: dict):
    docs = {"races": race, "league": SETTINGS}
    refs = {}
    for name, data in docs.items():
        ref = MagicMock()
        ref.get.return_value.exists = True
        ref.get.return_value.to_dict.return_value = data
        refs[name] = ref
    db = MagicMock()
    db.collection.side_effect = lambda name: MagicMock(document=lambda _id: refs[name])
    monkeypatch.setattr(rp, "reapply_active_transfers", lambda _db, _id, results: results)
    zwift, game = MagicMock(), MagicMock()
    processor = rp.ResultsProcessor(db, zwift, game)
    processor.save_league_standings = MagicMock()
    return processor, refs["races"], zwift


def _race(**extra) -> dict:
    return {
        "type": "points",
        "sprints": [{"id": "s", "count": 1, "key": "s_1"}],
        "results": {"1. Division": [_rider("1", 100, 5), _rider("2", 110, 6), _rider("3", 120, 7)]},
        **extra,
    }


def test_declassified_winner_moves_last_and_others_move_up(monkeypatch: pytest.MonkeyPatch) -> None:
    processor, race_ref, zwift = _processor(
        monkeypatch, _race(resultsPhase="finalized", manualDeclassifications=["1"])
    )

    rows = {r["zwiftId"]: r for r in processor.recalculate_race_points("race-1")["1. Division"]}

    assert rows["1"]["declassified"] is True
    assert (rows["1"]["finishRank"], rows["1"]["totalPoints"]) == (3, 6)
    assert (rows["2"]["finishRank"], rows["2"]["totalPoints"]) == (1, 13)
    assert (rows["3"]["finishRank"], rows["3"]["totalPoints"]) == (2, 10)
    update = race_ref.update.call_args.args[0]
    assert "resultsPhase" not in update
    processor.save_league_standings.assert_called_once()
    assert zwift.method_calls == []


@pytest.mark.parametrize("field", ["manualDQs", "manualDeclassifications"])
def test_marked_rider_loses_stored_sprint_columns(monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    processor, _ref, _zwift = _processor(monkeypatch, _race(resultsPhase="finalized", **{field: ["1"]}))

    rows = {r["zwiftId"]: r for r in processor.recalculate_race_points("race-1")["1. Division"]}

    assert (rows["1"]["sprintPoints"], rows["1"]["sprintDetails"]) == (0, {})
    assert rows["2"]["sprintDetails"] == {"s_1": 3}
    assert rows["3"]["sprintDetails"] == {"s_1": 2}


def test_rider_pushed_out_of_the_sprint_points_loses_the_column(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rider 1's DQ gives rider 4 the last sprint point; lifting the DQ takes it back."""
    race = _race(resultsPhase="finalized", manualDQs=["1"])
    race["results"]["1. Division"].append(_rider("4", 130, 8))
    processor, _ref, _zwift = _processor(monkeypatch, race)

    marked = {r["zwiftId"]: r for r in processor.recalculate_race_points("race-1")["1. Division"]}
    assert marked["4"]["sprintDetails"] == {"s_1": 1}

    race["results"] = {"1. Division": list(marked.values())}
    race["manualDQs"] = []
    lifted = {r["zwiftId"]: r for r in processor.recalculate_race_points("race-1")["1. Division"]}
    assert lifted["1"]["sprintDetails"] == {"s_1": 3}
    assert (lifted["4"]["sprintPoints"], lifted["4"]["sprintDetails"]) == (0, {})


@pytest.mark.parametrize(("phase", "expected"), [("provisional", 3), ("finalized", 0)])
def test_unfinished_rider_keeps_sprints_only_during_the_race(
    monkeypatch: pytest.MonkeyPatch, phase: str, expected: int
) -> None:
    race = _race(resultsPhase=phase)
    race["results"]["1. Division"][0]["finishTime"] = 0
    processor, _ref, _zwift = _processor(monkeypatch, race)

    rows = {r["zwiftId"]: r for r in processor.recalculate_race_points("race-1")["1. Division"]}

    assert rows["1"]["sprintPoints"] == expected
    assert bool(rows["1"]["sprintData"]) is (phase == "provisional")


def test_standings_failure_is_reported_when_required(monkeypatch: pytest.MonkeyPatch) -> None:
    processor, _ref, _zwift = _processor(monkeypatch, _race())
    processor.save_league_standings.side_effect = RuntimeError("boom")

    processor.recalculate_race_points("race-1")
    with pytest.raises(ResultsProcessingError):
        processor.recalculate_race_points("race-1", require_standings=True)


def _call_route(monkeypatch: pytest.MonkeyPatch, outcome):
    recalculate = MagicMock(**(
        {"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}
    ))
    monkeypatch.setattr(races, "db", MagicMock())
    monkeypatch.setattr(races, "get_zwift_service", MagicMock)
    monkeypatch.setattr(races, "get_zwift_game_service", MagicMock)
    monkeypatch.setattr(races, "ResultsProcessor", lambda *_a: MagicMock(recalculate_race_points=recalculate))
    with Flask(__name__).test_request_context(method="POST"):
        response, status = races.recalculate_results("race-1")
    return response.get_json(), status, recalculate


@pytest.mark.parametrize(("outcome", "expected"), [
    ({"1. Division": []}, 200),
    ({}, 409),
    (RaceNotFoundError("missing"), 404),
    (ResultsProcessingError("standings"), 500),
])
def test_route_status(monkeypatch: pytest.MonkeyPatch, outcome, expected: int) -> None:
    monkeypatch.setattr(races, "verify_admin_auth", lambda: None)
    _body, status, recalculate = _call_route(monkeypatch, outcome)
    assert status == expected
    recalculate.assert_called_once_with("race-1", require_standings=True)


def test_route_requires_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny() -> None:
        raise AuthzError("Forbidden", 403)

    monkeypatch.setattr(races, "verify_admin_auth", deny)
    _body, status, recalculate = _call_route(monkeypatch, {"1. Division": []})
    assert status == 403
    recalculate.assert_not_called()
