"""Results per rider for the profile page, and the route that serves them."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from flask import Flask

from authz import AuthzError
from routes import users_rider_routes
from routes.users import users_bp
from services.results.rider_history import build_season, rider_season


def _row(zwift_id, time=1000, **over):
    return {"zwiftId": zwift_id, "name": f"Rider {zwift_id}", "club": "Club", "finishTime": time,
            "raceStatus": "FIN" if time else "DNF", "totalPoints": 10, "finishRank": 9, **over}


def _credit(zwift_id):
    return _row(zwift_id, 0, raceStatus="XFER", categoryTransfer=True)


def _standing(zwift_id, total, *lines):
    return {"zwiftId": zwift_id, "name": f"Rider {zwift_id}", "totalPoints": total, "results": list(lines)}


RACES = {
    "classic": {"name": "Classic", "date": "2026-10-01T19:00", "stageRaceId": "one-day",
                "results": {"A": [_row("1"), _row("2")]}},
    "stage": {"name": "Stage 1", "date": "2026-11-01T19:00", "stageRaceId": "tour", "stageIndex": 1,
              "manualDeclassifications": ["2"],
              "results": {"A": [_row("2"), _row("1"), _row("3", 0)], "B": [_row("4"), _credit("1")]}},
    "cup": {"name": "Cup", "date": "2026-12-30T19:00", "stageRaceId": "special",
            "special": {"eventId": "special"}, "results": {"C": [_row("1")]}},
    "future": {"name": "Future", "date": "2027-01-07T19:00", "stageRaceId": "one-day"},
}
EVENTS = {
    "one-day": {"name": "Monument", "seasonClass": "monument", "standings": {"A": [_standing("1", 9)]}},
    "tour": {"name": "Tour", "seasonClass": "tour",
             "standings": {"A": [_standing("2", 50), _standing("1", 40)], "B": [_standing("1", 5)]}},
    "special": {"name": "Cup", "seasonClass": "special", "standings": {"C": [_standing("1", 7)]}},
}
STANDINGS = {
    # Not in points order: positions must not depend on the stored order.
    "A": [
        _standing("1", 100, {"source": "gc", "stageRaceId": "one-day", "points": 60},
                  {"source": "stage", "raceId": "stage", "points": 15},
                  {"source": "gc", "stageRaceId": "tour", "points": 25}),
        _standing("2", 120),
    ],
    "B": [_standing("1", 3)],
}


@pytest.fixture
def season():
    return build_season(RACES, EVENTS, STANDINGS)


def test_results_are_newest_first_with_the_position_on_the_results_page(season):
    results = season["1"]["results"]
    assert [(r["raceId"], r["category"], r["position"], r["riderCount"]) for r in results] == [
        ("cup", "C", 1, 1), ("stage", "A", 2, 3), ("classic", "A", 1, 2),
    ]


def test_season_points_come_from_the_race_or_its_one_day_event_never_a_special(season):
    points = {r["raceId"]: r["seasonPoints"] for r in season["1"]["results"]}
    assert points == {"cup": None, "stage": 15, "classic": 60}


def test_a_transfer_credit_is_not_a_race_ridden(season):
    assert [r["category"] for r in season["1"]["results"] if r["raceId"] == "stage"] == ["A"]
    assert season["4"]["results"][0]["riderCount"] == 1


def test_dnf_and_declassified(season):
    assert season["3"]["results"][0]["position"] is None
    assert season["2"]["results"][0]["declassified"] is True


def test_overall_results_cover_tours_and_specials_but_not_one_day_events(season):
    events = {e["eventId"]: e for e in rider_season(season["1"], "A")["events"]}
    assert set(events) == {"tour", "special"}
    assert (events["tour"]["position"], events["tour"]["seasonPoints"]) == (2, 25)


@pytest.mark.parametrize("category, expected", [("B", ("B", 1)), (None, ("A", 2)), ("Unknown", ("A", 2))])
def test_standing_is_the_riders_own_division_or_the_one_with_most_points(season, category, expected):
    standing = rider_season(season["1"], category)["standing"]
    assert (standing["category"], standing["position"]) == expected


def test_legacy_archives_without_events_work():
    legacy = build_season(
        {"r": {"name": "R", "date": "2026-02-01", "results": {"H40": [_row("1")]}}},
        {}, {"H40": [_standing("1", 20, {"raceId": "r", "points": 20})]},
    )
    assert legacy["1"]["results"][0]["seasonPoints"] == 20


@pytest.fixture
def client(monkeypatch, season):
    app = Flask(__name__)
    app.register_blueprint(users_bp)
    routes = users_rider_routes
    monkeypatch.setattr(routes, "db", MagicMock())
    monkeypatch.setattr(routes, "verify_user_token", lambda _req: {"uid": "u"})
    monkeypatch.setattr(routes, "_participant_rows", lambda _limit: [
        {"zwiftId": "1", "name": "Registered Name", "club": "New Club", "ligaCategory": {"category": "B"}},
        {"zwiftId": "9", "name": "New Rider", "club": "", "ligaCategory": None},
    ])
    monkeypatch.setattr(routes.shared_state, "cached", lambda _db, _key, _ttl, build: build())
    monkeypatch.setattr(routes, "load_current_season", lambda _db: season)
    monkeypatch.setattr(routes, "list_archived_seasons", lambda _db: [("old", "Old season")])
    monkeypatch.setattr(routes, "load_archived_season", lambda _db, _id: season)
    monkeypatch.setattr(routes, "_image_src", lambda zwift_id: f"https://example.com/{zwift_id}.jpg")
    monkeypatch.setattr(routes.predictor_snapshots, "scores_month_ago", lambda _db: {"1": {"rating": 1400.0}})
    return app.test_client()


def test_route_returns_the_rider_with_every_season(client):
    body = client.get("/riders/1").get_json()
    assert (body["name"], body["club"]) == ("Registered Name", "New Club")
    assert body["imageSrc"] == "https://example.com/1.jpg"
    assert body["scoresMonthAgo"] == {"rating": 1400.0}
    # Their division now decides the standing shown for this season only.
    assert [(s["name"], s["standing"]["category"]) for s in body["seasons"]] == [(None, "B"), ("Old season", "A")]


def test_route_knows_riders_who_only_raced_or_only_registered(client):
    raced = client.get("/riders/3").get_json()
    assert (raced["name"], raced["participant"]) == ("Rider 3", None)
    assert raced["imageSrc"] is None
    registered = client.get("/riders/9").get_json()
    assert (registered["name"], registered["seasons"]) == ("New Rider", [])
    assert registered["scoresMonthAgo"] == {}


def test_route_rejects_unknown_riders_and_visitors(client, monkeypatch):
    assert client.get("/riders/404").status_code == 404

    def refuse(_req):
        raise AuthzError("Missing token", 401)

    monkeypatch.setattr(users_rider_routes, "verify_user_token", refuse)
    assert client.get("/riders/1").status_code == 401
