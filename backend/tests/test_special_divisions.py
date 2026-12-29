"""Division grouping for vELO2 special events and riders choosing a higher division."""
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

import pytest

from services.special_divisions import (
    DivisionConfigError,
    SpecialDivisionContext,
    base_division,
    chosen_categories,
    default_divisions,
    division_names,
    division_options,
    effective_division,
    event_divisions,
    load_choice,
    save_choice,
    validate_divisions,
)

ORDER = ["Diamond", "Ruby", "Emerald", "Sapphire", "Amethyst", "Platinum", "Gold", "Silver", "Bronze", "Copper"]


def _rider(cat: str, zid: str = "1") -> dict:
    return {"zwiftId": zid, "zwiftRacing": {"velo2Category": cat}}


def _grouped(*groups: list[str]) -> dict:
    return {
        "id": "e1", "seasonClass": "special", "divisionRating": "velo2",
        "divisions": [{"name": "?", "velo2Categories": g} for g in groups],
    }


def test_default_is_one_division_per_category_a_to_j():
    divs = default_divisions()
    assert [d["name"] for d in divs] == list("ABCDEFGHIJ")
    assert [d["velo2Categories"] for d in divs] == [[c] for c in ORDER]


def test_names_follow_position_so_merging_leaves_bottom_letters_empty():
    # Merge Bronze + Copper: that division is I and J no longer exists (empty pen).
    event = _grouped(*[[c] for c in ORDER[:8]], ["Bronze", "Copper"])
    assert division_names(event) == list("ABCDEFGHI")
    assert base_division(_rider("Copper"), event) == "I"
    assert base_division(_rider("Bronze"), event) == "I"

    # Merge Diamond + Ruby at the top: everything below shifts up one letter.
    top = _grouped(["Diamond", "Ruby"], *[[c] for c in ORDER[2:]])
    assert base_division(_rider("Ruby"), top) == "A"
    assert base_division(_rider("Emerald"), top) == "B"
    assert base_division(_rider("Copper"), top) == "I"


def test_validation_rejects_gaps_overlaps_and_wrong_order():
    with pytest.raises(DivisionConfigError):
        validate_divisions([])
    with pytest.raises(DivisionConfigError):
        validate_divisions([{"velo2Categories": ORDER[:9]}])  # Copper missing
    with pytest.raises(DivisionConfigError):
        validate_divisions([{"velo2Categories": ORDER}, {"velo2Categories": ["Copper"]}])  # twice
    with pytest.raises(DivisionConfigError):
        validate_divisions([{"velo2Categories": ["Ruby", "Diamond", *ORDER[2:]]}])  # out of order
    with pytest.raises(DivisionConfigError):
        validate_divisions([{"velo2Categories": [*ORDER, "Tin"]}])  # unknown
    ok = validate_divisions([{"name": "ignored", "velo2Categories": [c.lower() for c in ORDER]}])
    assert ok == [{"name": "A", "velo2Categories": ORDER}]


def test_invalid_stored_grouping_falls_back_to_default():
    event = {"divisions": [{"velo2Categories": ["Diamond"]}]}
    assert event_divisions(event) == default_divisions()


def test_options_are_own_division_and_every_higher_one():
    event = _grouped(["Diamond", "Ruby"], ["Emerald"], ["Sapphire"], *[[c] for c in ORDER[4:]])
    assert division_options(event, "C") == ["A", "B", "C"]
    assert division_options(event, "A") == ["A"]
    assert division_options(event, None) == []


def test_effective_division_honours_only_higher_choices():
    event = {"id": "e1"}  # default A–J
    rider = _rider("Sapphire")  # D
    assert effective_division(rider, event) == "D"
    assert effective_division(rider, event, "B") == "B"
    assert effective_division(rider, event, "F") == "D"  # lower: ignored
    assert effective_division(rider, event, "Z") == "D"  # unknown: ignored
    assert effective_division({}, event, "A") is None  # no vELO2


def test_choice_becomes_moot_after_regroup():
    # Rider chose B (Ruby) while in C (Emerald); merging Ruby + Emerald makes B their own division.
    event = _grouped(["Diamond"], ["Ruby", "Emerald"], *[[c] for c in ORDER[3:]])
    assert effective_division(_rider("Emerald"), event, "B") == "B"
    assert division_options(event, base_division(_rider("Emerald"), event)) == ["A", "B"]


def test_context_uses_each_riders_choice():
    ctx = SpecialDivisionContext({"id": "e1"}, {"7": "Diamond"})
    assert ctx.division_for(_rider("Ruby", zid="7")) == "A"
    assert ctx.division_for(_rider("Ruby", zid="8")) == "B"


def _stored_choice(event: dict, division: str) -> tuple[MagicMock, dict]:
    """A db holding one choice, written by save_choice under ``event``'s grouping."""
    db = MagicMock()
    ref = db.collection.return_value.document.return_value.collection.return_value.document.return_value
    save_choice(db, event, "1", division)
    stored = ref.set.call_args[0][0]
    ref.get.return_value.to_dict.return_value = stored
    return db, stored


def test_choice_follows_its_category_when_letters_shift():
    # Copper rider chose H (Silver). Merging Platinum + Gold makes Silver G and Bronze H.
    db, stored = _stored_choice({"id": "e1"}, "H")
    merged = _grouped(*[[c] for c in ORDER[:5]], ["Platinum", "Gold"], *[[c] for c in ORDER[7:]])

    assert load_choice(db, {"id": "e1"}, "1") == "H"
    assert load_choice(db, merged, "1") == "G"
    ctx = SpecialDivisionContext(merged, chosen_categories(merged, {"1": stored}))
    assert ctx.division_for(_rider("Copper")) == "G"


def test_choice_survives_merging_and_splitting_again():
    # Silver rider chose F (Platinum); it stays the top half after a merge is undone.
    _db, stored = _stored_choice({"id": "e1"}, "F")
    merged = _grouped(*[[c] for c in ORDER[:5]], ["Platinum", "Gold", "Silver"], ["Bronze"], ["Copper"])
    for event, expected in ((merged, "F"), ({"id": "e1"}, "F")):
        ctx = SpecialDivisionContext(event, chosen_categories(event, {"1": stored}))
        assert ctx.division_for(_rider("Silver")) == expected


def test_choice_of_a_merged_division_goes_to_its_nearest_part_when_split():
    merged = _grouped(*[[c] for c in ORDER[:5]], ["Platinum", "Gold"], *[[c] for c in ORDER[7:]])
    db, _stored = _stored_choice(merged, "F")
    assert load_choice(db, {"id": "e1"}, "1") == "G"  # Gold


def test_choice_stored_with_only_a_letter_still_counts():
    assert chosen_categories({"id": "e1"}, {"1": {"division": "B"}, "2": {"division": "Z"}}) == {"1": "Ruby"}


# ---------------------------------------------------------------------------
# Rider endpoint: PUT /special-events/<id>/my-division
# ---------------------------------------------------------------------------

@pytest.fixture
def choose_client(monkeypatch):
    from flask import Flask
    import routes.admin_specials as mod

    state = {
        "event": {"id": "e1", "seasonClass": "special", "divisionRating": "velo2", "divisionsConfirmed": True},
        "races": [{"id": "r1", "date": "2099-12-30T18:00:00Z"}],
        "saved": [],
    }
    monkeypatch.setattr(mod, "db", MagicMock())
    monkeypatch.setattr(mod, "_auth_user", lambda: ("1", _rider("Sapphire", zid="1")))  # base D
    monkeypatch.setattr(mod, "load_event", lambda _db, _id: state["event"])
    monkeypatch.setattr(mod, "event_races", lambda _db, _id: state["races"])
    monkeypatch.setattr(mod, "save_choice", lambda _db, ev, zid, div: state["saved"].append((ev["id"], zid, div)))
    monkeypatch.setattr(mod, "reroute_special_signups", lambda *a, **k: {"moved": [], "kept": [], "failed": []})
    monkeypatch.setattr(mod, "rider_division_info", lambda *a, **k: {})
    app = Flask(__name__)
    app.register_blueprint(mod.specials_bp)
    return app.test_client(), state


def test_rider_can_choose_higher_division(choose_client):
    client, state = choose_client
    res = client.put("/special-events/e1/my-division", json={"division": "B"})
    assert res.status_code == 200, res.get_json()
    assert state["saved"] == [("e1", "1", "B")]


def test_rider_back_to_own_division_clears_choice(choose_client):
    client, state = choose_client
    assert client.put("/special-events/e1/my-division", json={"division": "D"}).status_code == 200
    assert client.put("/special-events/e1/my-division", json={"division": None}).status_code == 200
    assert state["saved"] == [("e1", "1", None), ("e1", "1", None)]


def test_rider_cannot_choose_lower_division(choose_client):
    client, state = choose_client
    res = client.put("/special-events/e1/my-division", json={"division": "F"})
    assert res.status_code == 400
    assert state["saved"] == []


def test_no_choice_before_divisions_are_confirmed(choose_client):
    client, state = choose_client
    state["event"]["divisionsConfirmed"] = False
    assert client.put("/special-events/e1/my-division", json={"division": "B"}).status_code == 409


def test_no_choice_after_first_race_started(choose_client):
    client, state = choose_client
    state["races"] = [{"id": "r1", "date": "2000-01-01T18:00:00Z"}]
    assert client.put("/special-events/e1/my-division", json={"division": "B"}).status_code == 409
    assert state["saved"] == []


def test_pen_check_reads_multi_mode_custom_category():
    from routes.admin_specials import race_configured_categories

    multi = {"eventMode": "multi", "eventConfiguration": [
        {"customCategory": "A", "eventId": "1"}, {"customCategory": "B", "eventId": "2"},
    ]}
    grouped = {"eventMode": "grouped", "raceGroups": [
        {"categories": [{"category": "A"}, {"category": "B"}]},
        {"categories": [{"category": "F"}]},
    ]}
    assert race_configured_categories(multi) == ["A", "B"]
    assert race_configured_categories(grouped) == ["A", "B", "F"]


def test_velo2_category_rank_tolerates_case_and_unknown_names():
    from services.participant_rows import _velo2_category_rank

    assert _velo2_category_rank("Diamond") == 1
    assert _velo2_category_rank("copper ") == 10
    assert _velo2_category_rank("Tin") is None
    assert _velo2_category_rank(None) is None


def test_overview_counts_a_rider_in_two_races_once(monkeypatch):
    import routes.admin_specials as mod

    def signup(zid, status="registered"):
        doc = MagicMock(id=zid)
        doc.to_dict.return_value = {"zwiftId": zid, "status": status}
        return doc

    signups = {
        "r1": [signup("1"), signup("2"), signup("4", "failed")],
        "r2": [signup("1"), signup("3", "pending")],
    }
    db = MagicMock()
    db.collection.return_value.document.side_effect = lambda race_id: MagicMock(
        **{"collection.return_value.stream.return_value": signups[race_id]})
    monkeypatch.setattr(mod, "db", db)
    monkeypatch.setattr(mod, "event_races", lambda _db, _id: [{"id": "r1"}, {"id": "r2"}])
    monkeypatch.setattr(mod, "load_choices", lambda _db, _id: {"2": {"division": "A"}})
    monkeypatch.setattr(mod, "_users_by_zwift_id", lambda: {
        "1": _rider("Diamond", "1"), "2": _rider("Ruby", "2"),
        "3": _rider("Diamond", "3"), "4": _rider("Ruby", "4"),
    })

    overview = mod._overview({"id": "e1"})

    assert overview["signedUpRiders"] == [
        {"category": "Diamond", "chosenCategory": None, "riders": 2},
        {"category": "Ruby", "chosenCategory": "Diamond", "riders": 1},
    ]
    assert [r["signups"] for r in overview["races"]] == [2, 2]
    assert [r["signupsByDivision"] for r in overview["races"]] == [{"A": 2}, {"A": 2}]


@pytest.mark.parametrize("ids", [["835", "uidABC"], ["uidABC", "835"]])
def test_leftover_login_doc_does_not_replace_the_rider(monkeypatch, ids):
    import routes.admin_specials as mod

    data = {"835": _rider("Sapphire", "835"), "uidABC": {"zwiftId": "835"}}
    docs = []
    for doc_id in ids:
        doc = MagicMock(id=doc_id)
        doc.to_dict.return_value = data[doc_id]
        docs.append(doc)
    db = MagicMock()
    db.collection.return_value.stream.return_value = docs
    monkeypatch.setattr(mod, "db", db)

    assert mod._users_by_zwift_id() == {"835": _rider("Sapphire", "835")}
