"""Race restriction: held signups stay on the site but off Zwift pens."""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import race_signups as rs  # noqa: E402
from tests import test_race_signups as signup_tests  # noqa: E402
from tests.test_race_signups import (  # noqa: E402
    THE_CLASSIC_RACE,
    FakeDB,
    FakeZwiftService,
    _future_date,
    _past_date,
    _user,
)

# Reuse the signup test fixtures (assigned, not imported, so test args can share their names).
fake_db = signup_tests.fake_db
zwift = signup_tests.zwift

RESTRICTED = {"raceRestriction": {"active": True, "reason": "Kontingent"}}


def _registered(subgroup: str = "7158672") -> dict:
    return {
        "status": "registered",
        "ligaCategory": "Gold",
        "subgroupId": subgroup,
        "zwiftUserId": "uuid-100001",
        "eventId": "5593353",
    }


def test_restricted_signup_is_held_without_zwift(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("r1", {**THE_CLASSIC_RACE, "name": "Classic", "date": _future_date()})

    result = rs.signup_rider("r1", "100001", _user(**RESTRICTED))

    assert result["status"] == "held"
    zwift.batch_register_participants.assert_not_called()
    stored = fake_db.signups["r1"]["100001"].to_dict()
    assert stored["status"] == "held"
    assert stored["heldFromStatus"] == "pending"
    assert stored["zwiftUserId"] == "uuid-100001"


def test_hold_unregisters_future_pens_and_leaves_started_races(
    fake_db: FakeDB, zwift: FakeZwiftService,
) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_race("pending", {"name": "Uden event", "date": _future_date(), "preRegisterAllowed": True})
    fake_db.add_race("started", {**THE_CLASSIC_RACE, "name": "I gang", "date": _past_date()})
    fake_db.add_signup("future", "100001", _registered())
    fake_db.add_signup("pending", "100001", {"status": "pending", "zwiftUserId": "uuid-100001"})
    fake_db.add_signup("started", "100001", _registered())

    summary = rs.hold_rider_signups("100001")

    assert sorted(h["raceId"] for h in summary["held"]) == ["future", "pending"]
    assert summary["kept"][0]["raceId"] == "started"
    zwift.batch_unregister_participants.assert_called_once_with(
        event_subgroup_id="7158672", public_ids=["uuid-100001"],
    )
    future = fake_db.signups["future"]["100001"].to_dict()
    assert future["status"] == "held"
    assert future["heldFromStatus"] == "registered"
    assert future["subgroupId"] == ""
    assert fake_db.signups["pending"]["100001"].to_dict()["status"] == "held"
    assert fake_db.signups["started"]["100001"].to_dict()["status"] == "registered"


def test_hold_keeps_status_when_zwift_unregister_fails(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_signup("future", "100001", _registered())
    zwift.batch_unregister_participants.return_value = (502, {"message": "down"})

    summary = rs.hold_rider_signups("100001")

    assert summary["failed"][0]["reason"] == "down"
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "registered"
    assert stored["lastError"] == "down"


def test_release_puts_held_signups_back_on_zwift(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_race("started", {**THE_CLASSIC_RACE, "name": "I gang", "date": _past_date()})
    fake_db.add_user("100001", _user(raceRestriction={"active": False}))
    held = {"status": "held", "heldFromStatus": "registered", "zwiftUserId": "uuid-100001", "subgroupId": ""}
    fake_db.add_signup("future", "100001", dict(held))
    fake_db.add_signup("started", "100001", dict(held))

    summary = rs.release_rider_signups("100001")

    assert [r["raceId"] for r in summary["released"]] == ["future"]
    assert summary["released"][0]["status"] == "registered"
    assert summary["kept"][0]["raceId"] == "started"
    zwift.batch_register_participants.assert_called_once()
    assert zwift.batch_register_participants.call_args.kwargs["public_ids"] == ["uuid-100001"]
    assert fake_db.signups["future"]["100001"].to_dict()["status"] == "registered"
    assert fake_db.signups["started"]["100001"].to_dict()["status"] == "held"


def test_release_without_event_leaves_signup_pending(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("later", {"name": "Senere", "date": _future_date(), "preRegisterAllowed": True})
    fake_db.add_signup("later", "100001", {"status": "held", "zwiftUserId": "uuid-100001"})

    summary = rs.release_rider_signups("100001")

    assert summary["released"] == [{"raceId": "later", "raceName": "Senere", "status": "pending"}]
    zwift.batch_register_participants.assert_not_called()


def test_sync_skips_held_and_holds_restricted_riders(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("r1", {**THE_CLASSIC_RACE, "name": "Classic", "date": _future_date()})
    fake_db.add_user("1", _user(zwiftId="1", zwiftUserId="uuid-1"))
    fake_db.add_user("2", _user(zwiftId="2", zwiftUserId="uuid-2", **RESTRICTED))
    fake_db.add_signup("r1", "1", {"status": "held", "zwiftUserId": "uuid-1"})
    fake_db.add_signup("r1", "2", {"status": "pending", "zwiftUserId": "uuid-2"})

    summary = rs.sync_race_signups("r1", include_reroutes=True)

    assert summary["skipped"] == 2
    zwift.batch_register_participants.assert_not_called()
    assert fake_db.signups["r1"]["1"].to_dict()["status"] == "held"
    assert fake_db.signups["r1"]["2"].to_dict()["status"] == "held"


def test_unsignup_held_deletes_without_zwift(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("r1", {**THE_CLASSIC_RACE, "name": "Classic", "date": _future_date()})
    fake_db.add_signup("r1", "100001", {"status": "held", "zwiftUserId": "uuid-100001"})

    rs.unsignup_rider("r1", "100001", _user(**RESTRICTED))

    assert not fake_db.signups["r1"]["100001"].exists
    zwift.batch_unregister_participants.assert_not_called()


def test_held_signups_are_hidden_from_lists_and_counts(fake_db: FakeDB) -> None:
    fake_db.add_race("r1", {"name": "Race", "date": _future_date()})
    fake_db.add_signup("r1", "1", {"status": "registered"})
    fake_db.add_signup("r1", "2", {"status": "held"})

    assert [s["zwiftId"] for s in rs.list_race_signups("r1")] == ["1"]
    assert rs.count_signups_by_race() == {"r1": 1}


@pytest.mark.parametrize("data,expected", [
    ({}, False),
    ({"raceRestriction": {"active": False}}, False),
    ({"raceRestriction": {"active": "yes"}}, False),
    (RESTRICTED, True),
])
def test_is_race_restricted(data: dict, expected: bool) -> None:
    assert rs.is_race_restricted(data) is expected


def test_restriction_route_sets_flag_before_holding(monkeypatch: pytest.MonkeyPatch) -> None:
    from flask import Flask

    from routes import admin_notices
    from tests.test_race_signups import FakeDB as SignupDB

    db = SignupDB()
    db.add_user("100001", _user())
    monkeypatch.setattr(admin_notices, "db", db)
    monkeypatch.setattr(admin_notices, "require_admin", lambda _r: {"uid": "admin1", "admin": True})
    seen: list[bool] = []

    def fake_hold(zwift_id):
        seen.append(db.user_docs["100001"].to_dict()["raceRestriction"]["active"])
        return {"held": [{"raceId": "r1"}], "failed": [], "kept": []}

    monkeypatch.setattr(admin_notices, "hold_rider_signups", fake_hold)
    monkeypatch.setattr(admin_notices, "release_rider_signups", lambda zid: {"released": [], "failed": [], "kept": []})

    app = Flask(__name__)
    body = {"active": True, "reason": "Kontingent 2027"}
    with app.test_request_context("/admin/users/100001/race-restriction", method="POST", json=body):
        response, status = admin_notices.admin_set_race_restriction("100001")

    assert status == 200
    assert seen == [True]
    payload = response.get_json()
    assert payload["restriction"]["active"] is True
    assert payload["restriction"]["reason"] == "Kontingent 2027"
    assert payload["restriction"]["setBy"] == "admin1"

    with app.test_request_context("/admin/users/100001/race-restriction", method="POST", json={"active": False}):
        response, status = admin_notices.admin_set_race_restriction("100001")
    assert status == 200
    stored = db.user_docs["100001"].to_dict()["raceRestriction"]
    assert stored["active"] is False
    assert stored["liftedBy"] == "admin1"
    assert stored["reason"] == "Kontingent 2027"


def test_restriction_route_requires_boolean_active(monkeypatch: pytest.MonkeyPatch) -> None:
    from flask import Flask

    from routes import admin_notices

    monkeypatch.setattr(admin_notices, "require_admin", lambda _r: {"uid": "admin1", "admin": True})
    app = Flask(__name__)
    with app.test_request_context("/admin/users/1/race-restriction", method="POST", json={"active": "yes"}):
        _response, status = admin_notices.admin_set_race_restriction("1")
    assert status == 400


def _stuck_registered(fake_db: FakeDB) -> None:
    """Restricted rider whose earlier Zwift unregister failed: still on a pen."""
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_user("100001", _user(category="Diamond", **RESTRICTED))
    fake_db.add_signup("future", "100001", {
        "status": "registered",
        "ligaCategory": "Diamond",
        "subgroupId": "7158672",
        "zwiftUserId": "uuid-100001",
        "eventId": "5593351",
    })


def test_reroute_never_registers_a_restricted_rider(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    _stuck_registered(fake_db)

    summary = rs.reroute_open_signups("100001", "Ruby", zwift_service=zwift)

    zwift.batch_register_participants.assert_not_called()
    zwift.batch_unregister_participants.assert_called_once_with(
        event_subgroup_id="7158672", public_ids=["uuid-100001"],
    )
    assert summary["moved"] == []
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "held"
    assert stored["subgroupId"] == ""


def test_reroute_reports_a_restricted_rider_zwift_still_refuses(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    _stuck_registered(fake_db)
    zwift.batch_unregister_participants.return_value = (502, {"message": "down"})

    summary = rs.reroute_open_signups("100001", "Ruby", zwift_service=zwift)

    zwift.batch_register_participants.assert_not_called()
    assert summary["failed"][0]["raceId"] == "future"
    assert fake_db.signups["future"]["100001"].to_dict()["subgroupId"] == "7158672"


def test_special_reroute_never_registers_a_restricted_rider(
    fake_db: FakeDB, zwift: FakeZwiftService, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stuck_registered(fake_db)
    import services.special_divisions as special_divisions

    monkeypatch.setattr(special_divisions, "event_races", lambda _db, _eid: [{"id": "future"}])

    rs.reroute_special_signups("100001", fake_db.users["100001"], "ev1", zwift_service=zwift)

    zwift.batch_register_participants.assert_not_called()
    assert fake_db.signups["future"]["100001"].to_dict()["status"] == "held"


def test_category_transfer_never_registers_a_restricted_rider(
    fake_db: FakeDB, zwift: FakeZwiftService, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import extensions
    from services import category_transfer

    _stuck_registered(fake_db)
    monkeypatch.setattr(extensions, "get_zwift_service", lambda: zwift, raising=False)

    errors = category_transfer._move_pens(fake_db, [{
        "raceId": "future",
        "zwiftId": "100001",
        "status": "registered",
        "fromCategory": "Diamond",
        "toCategory": "Ruby",
        "fromSubgroupId": "7158672",
        "toSubgroupId": "7158673",
        "zwiftUserId": "uuid-100001",
    }])

    assert errors == []
    zwift.batch_register_participants.assert_not_called()
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "held"
    assert stored["ligaCategory"] == "Diamond"


def test_hold_uses_the_profile_public_id_when_the_signup_has_none(
    fake_db: FakeDB, zwift: FakeZwiftService,
) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_user("100001", _user(**RESTRICTED))
    fake_db.add_signup("future", "100001", {**_registered(), "zwiftUserId": ""})

    rs.hold_rider_signups("100001")

    zwift.batch_unregister_participants.assert_called_once_with(
        event_subgroup_id="7158672", public_ids=["uuid-100001"],
    )
    assert fake_db.signups["future"]["100001"].to_dict()["status"] == "held"


def test_hold_never_marks_held_without_a_pen_to_leave(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_signup("future", "100001", {**_registered(), "subgroupId": ""})

    summary = rs.hold_rider_signups("100001")

    zwift.batch_unregister_participants.assert_not_called()
    assert summary["held"] == []
    assert summary["failed"][0]["reason"] == rs.NO_PEN_TO_LEAVE_ERROR
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "registered"
    assert stored["lastError"] == rs.NO_PEN_TO_LEAVE_ERROR


def test_sync_keeps_a_restricted_signup_registered_when_it_cannot_leave_the_pen(
    fake_db: FakeDB, zwift: FakeZwiftService,
) -> None:
    fake_db.add_race("r1", {**THE_CLASSIC_RACE, "name": "Classic", "date": _future_date()})
    fake_db.add_user("2", _user(zwiftId="2", zwiftUserId="uuid-2", **RESTRICTED))
    fake_db.add_signup("r1", "2", {"status": "registered", "zwiftUserId": "uuid-2", "subgroupId": "7158672"})
    zwift.batch_unregister_participants.return_value = (502, {"message": "down"})

    summary = rs.sync_race_signups("r1", include_reroutes=True)

    assert summary["failed"] == 1
    zwift.batch_register_participants.assert_not_called()
    stored = fake_db.signups["r1"]["2"].to_dict()
    assert stored["status"] == "registered"
    assert stored["lastError"] == "down"


def test_signup_reports_registered_when_a_restricted_rider_cannot_leave_the_pen(
    fake_db: FakeDB, zwift: FakeZwiftService,
) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_user("100001", _user(**RESTRICTED))
    fake_db.add_signup("future", "100001", _registered())
    zwift.batch_unregister_participants.return_value = (502, {"message": "down"})

    result = rs.signup_rider("future", "100001", _user(**RESTRICTED))

    assert result["status"] == "registered"
    assert result["message"] == rs.RESTRICTED_STILL_ON_ZWIFT_MESSAGE
    zwift.batch_register_participants.assert_not_called()


def _failed_on_pen() -> dict:
    """A failed unsignup or half-failed move: status failed, rider still on the pen."""
    return {**_registered(), "status": "failed", "lastError": "down"}


def test_hold_takes_a_failed_signup_off_its_pen_first(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_signup("future", "100001", _failed_on_pen())

    summary = rs.hold_rider_signups("100001")

    zwift.batch_unregister_participants.assert_called_once_with(
        event_subgroup_id="7158672", public_ids=["uuid-100001"],
    )
    assert summary["held"] == [{"raceId": "future", "raceName": "Næste", "fromStatus": "failed"}]
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "held"
    assert stored["heldFromStatus"] == "failed"
    assert stored["subgroupId"] == ""


def test_hold_keeps_a_failed_signup_on_its_pen_when_zwift_refuses(
    fake_db: FakeDB, zwift: FakeZwiftService,
) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_signup("future", "100001", _failed_on_pen())
    zwift.batch_unregister_participants.return_value = (502, {"message": "still down"})

    summary = rs.hold_rider_signups("100001")

    assert summary["failed"][0]["reason"] == "still down"
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "failed"
    assert stored["subgroupId"] == "7158672"
    assert stored["lastError"] == "still down"


def test_sync_takes_a_restricted_failed_signup_off_its_pen(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("r1", {**THE_CLASSIC_RACE, "name": "Classic", "date": _future_date()})
    fake_db.add_user("100001", _user(**RESTRICTED))
    fake_db.add_signup("r1", "100001", _failed_on_pen())

    rs.sync_race_signups("r1", include_reroutes=True)

    zwift.batch_register_participants.assert_not_called()
    zwift.batch_unregister_participants.assert_called_once_with(
        event_subgroup_id="7158672", public_ids=["uuid-100001"],
    )
    assert fake_db.signups["r1"]["100001"].to_dict()["status"] == "held"


def test_signup_by_restricted_rider_takes_a_failed_signup_off_its_pen(
    fake_db: FakeDB, zwift: FakeZwiftService,
) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_user("100001", _user(**RESTRICTED))
    fake_db.add_signup("future", "100001", _failed_on_pen())

    result = rs.signup_rider("future", "100001", _user(**RESTRICTED))

    assert result["status"] == "held"
    zwift.batch_unregister_participants.assert_called_once()
    zwift.batch_register_participants.assert_not_called()
    assert fake_db.signups["future"]["100001"].to_dict()["heldFromStatus"] == "failed"


def test_signup_by_restricted_rider_keeps_the_real_prior_status(fake_db: FakeDB, zwift: FakeZwiftService) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_signup("future", "100001", {"status": "failed", "zwiftUserId": "uuid-100001", "subgroupId": ""})

    result = rs.signup_rider("future", "100001", _user(**RESTRICTED))

    assert result["status"] == "held"
    zwift.batch_unregister_participants.assert_not_called()
    assert fake_db.signups["future"]["100001"].to_dict()["heldFromStatus"] == "failed"


def test_sync_leaves_a_restricted_rider_on_the_pen_of_a_started_race(
    fake_db: FakeDB, zwift: FakeZwiftService,
) -> None:
    fake_db.add_race("started", {**THE_CLASSIC_RACE, "name": "I gang", "date": _past_date()})
    fake_db.add_user("100001", _user(**RESTRICTED))
    fake_db.add_signup("started", "100001", _registered())

    summary = rs.sync_race_signups("started", include_reroutes=True)

    assert summary["skipped"] == 1
    zwift.batch_unregister_participants.assert_not_called()
    zwift.batch_register_participants.assert_not_called()
    stored = fake_db.signups["started"]["100001"].to_dict()
    assert stored["status"] == "registered"
    assert stored["subgroupId"] == "7158672"


def test_same_pen_category_transfer_holds_a_restricted_rider(
    fake_db: FakeDB, zwift: FakeZwiftService, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import extensions
    from services import category_transfer

    _stuck_registered(fake_db)
    monkeypatch.setattr(extensions, "get_zwift_service", lambda: zwift, raising=False)

    errors = category_transfer._move_pens(fake_db, [{
        "raceId": "future",
        "zwiftId": "100001",
        "status": "registered",
        "fromCategory": "Diamond",
        "toCategory": "Ruby",
        "fromSubgroupId": "7158672",
        "toSubgroupId": "7158672",
        "zwiftUserId": "uuid-100001",
    }])

    assert errors == []
    zwift.batch_register_participants.assert_not_called()
    zwift.batch_unregister_participants.assert_called_once_with(
        event_subgroup_id="7158672", public_ids=["uuid-100001"],
    )
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "held"
    assert stored["ligaCategory"] == "Diamond"
    assert stored["subgroupId"] == ""


def test_category_transfer_leaves_a_held_signup_untouched(
    fake_db: FakeDB, zwift: FakeZwiftService, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import extensions
    from services import category_transfer

    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_user("100001", _user(category="Diamond", **RESTRICTED))
    fake_db.add_signup("future", "100001", {
        "status": "held", "ligaCategory": "Diamond", "subgroupId": "", "zwiftUserId": "uuid-100001",
    })
    monkeypatch.setattr(extensions, "get_zwift_service", lambda: zwift, raising=False)

    category_transfer._move_pens(fake_db, [{
        "raceId": "future",
        "zwiftId": "100001",
        "status": "held",
        "fromCategory": "Diamond",
        "toCategory": "Ruby",
        "fromSubgroupId": "",
        "toSubgroupId": "7158673",
        "zwiftUserId": "uuid-100001",
    }])

    zwift.batch_register_participants.assert_not_called()
    zwift.batch_unregister_participants.assert_not_called()
    stored = fake_db.signups["future"]["100001"].to_dict()
    assert stored["status"] == "held"
    assert stored["ligaCategory"] == "Diamond"
    assert stored["subgroupId"] == ""


@pytest.mark.parametrize("restricted", [True, False])
def test_unsignup_leaves_the_pen_of_a_failed_signup_first(
    fake_db: FakeDB, zwift: FakeZwiftService, restricted: bool,
) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_signup("future", "100001", _failed_on_pen())
    user = _user(**RESTRICTED) if restricted else _user()

    result = rs.unsignup_rider("future", "100001", user)

    assert result["status"] == "removed"
    zwift.batch_unregister_participants.assert_called_once_with(
        event_subgroup_id="7158672", public_ids=["uuid-100001"],
    )
    assert not fake_db.signups["future"]["100001"].exists


@pytest.mark.parametrize("restricted", [True, False])
def test_unsignup_keeps_a_failed_signup_when_zwift_refuses(
    fake_db: FakeDB, zwift: FakeZwiftService, restricted: bool,
) -> None:
    fake_db.add_race("future", {**THE_CLASSIC_RACE, "name": "Næste", "date": _future_date()})
    fake_db.add_signup("future", "100001", _failed_on_pen())
    zwift.batch_unregister_participants.return_value = (502, {"message": "still down"})
    user = _user(**RESTRICTED) if restricted else _user()

    with pytest.raises(rs.SignupError):
        rs.unsignup_rider("future", "100001", user)

    stored = fake_db.signups["future"]["100001"].to_dict()
    assert fake_db.signups["future"]["100001"].exists
    assert stored["status"] == "failed"
    assert stored["subgroupId"] == "7158672"
    assert stored["lastError"] == "still down"
