"""Admin notices shown to logged-in riders."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import notices as ns  # noqa: E402


class Doc:
    def __init__(self, doc_id: str, data: dict | None):
        self.id = doc_id
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data or {})


class Ref:
    def __init__(self, store: dict, doc_id: str):
        self._store = store
        self.id = doc_id

    def get(self):
        return Doc(self.id, self._store.get(self.id))

    def set(self, data, merge=False):
        if merge and self.id in self._store:
            current = self._store[self.id]
            for k, v in data.items():
                if isinstance(v, dict) and isinstance(current.get(k), dict):
                    current[k] = {**current[k], **v}
                else:
                    current[k] = v
        else:
            self._store[self.id] = dict(data)

    def update(self, data):
        """Like Firestore: the doc must exist; dotted keys set one nested field."""
        if self.id not in self._store:
            raise KeyError(f"No document to update: {self.id}")
        current = self._store[self.id]
        for key, value in data.items():
            *parents, leaf = key.split(".")
            target = current
            for part in parents:
                target = target.setdefault(part, {})
            target[leaf] = value

    def delete(self):
        self._store.pop(self.id, None)


class Col:
    def __init__(self, store: dict, filters=None):
        self._store = store
        self._filters = filters or []
        self._next = 0

    def document(self, doc_id: str | None = None):
        if doc_id is None:
            self._next += 1
            doc_id = f"n{len(self._store) + self._next}"
        return Ref(self._store, doc_id)

    def where(self, field, op, value):
        assert op == "=="
        return Col(self._store, self._filters + [(field, value)])

    def select(self, _fields):
        return self

    def stream(self):
        out = []
        for doc_id, data in self._store.items():
            if all(data.get(f) == v for f, v in self._filters):
                out.append(Doc(doc_id, data))
        return out


class FakeDB:
    def __init__(self):
        self.stores = {"notices": {}, "users": {}}

    def collection(self, name: str):
        return Col(self.stores[name])


@pytest.fixture
def db() -> FakeDB:
    return FakeDB()


def _notice(db: FakeDB, **body) -> dict:
    base = {"title": "Hej", "message": "Besked", "kind": "closable", "audience": "all"}
    return ns.create_notice(db, {**base, **body}, "admin1")


def _ids(notices: list[dict]) -> list[str]:
    return [n["id"] for n in notices]


def test_rider_sees_global_and_own_notices_only(db: FakeDB) -> None:
    global_notice = _notice(db, title="Alle")
    mine = _notice(db, title="Min", audience="user", zwiftId="1")
    _notice(db, title="Andens", audience="user", zwiftId="2")

    assert sorted(_ids(ns.active_notices_for(db, "1", {}))) == sorted([global_notice["id"], mine["id"]])


def test_closed_closable_notice_is_hidden_but_permanent_is_not(db: FakeDB) -> None:
    closable = _notice(db, kind="closable")
    permanent = _notice(db, kind="permanent", severity="danger")
    db.stores["users"]["1"] = {"zwiftId": "1"}

    ns.dismiss_notice(db, "1", "1", closable["id"])
    with pytest.raises(ns.NoticeError) as exc:
        ns.dismiss_notice(db, "1", "1", permanent["id"])
    assert exc.value.status_code == 400

    user = db.stores["users"]["1"]
    assert _ids(ns.active_notices_for(db, "1", user)) == [permanent["id"]]


def test_rider_cannot_close_another_riders_notice(db: FakeDB) -> None:
    other = _notice(db, audience="user", zwiftId="2")
    with pytest.raises(ns.NoticeError) as exc:
        ns.dismiss_notice(db, "1", "1", other["id"])
    assert exc.value.status_code == 404


def test_inactive_and_out_of_window_notices_are_hidden(db: FakeDB) -> None:
    now = datetime.now(timezone.utc)
    _notice(db, active=False)
    _notice(db, startsAt=(now + timedelta(days=1)).isoformat())
    _notice(db, endsAt=(now - timedelta(days=1)).isoformat())
    live = _notice(db, endsAt=(now + timedelta(days=1)).isoformat())

    assert _ids(ns.active_notices_for(db, "1", {})) == [live["id"]]


def test_rider_view_leaves_out_admin_fields(db: FakeDB) -> None:
    _notice(db, linkUrl="/races", linkLabel="Se løb")
    [notice] = ns.active_notices_for(db, "1", {})
    assert set(notice) == {"id", "title", "message", "severity", "kind", "linkUrl", "linkLabel"}


def test_danger_and_permanent_sort_first(db: FakeDB) -> None:
    info = _notice(db, severity="info")
    danger = _notice(db, severity="danger", kind="closable")
    danger_perm = _notice(db, severity="danger", kind="permanent")
    assert _ids(ns.active_notices_for(db, "1", {})) == [danger_perm["id"], danger["id"], info["id"]]


@pytest.mark.parametrize("body,error", [
    ({"title": ""}, "Title is required"),
    ({"severity": "loud"}, "Invalid severity"),
    ({"kind": "sometimes"}, "Invalid kind"),
    ({"audience": "user"}, "A rider notice needs a zwiftId"),
    ({"linkUrl": "javascript:alert(1)"}, "Link must start with / or https://"),
    ({"linkUrl": "//evil.example"}, "Link must start with / or https://"),
])
def test_invalid_input_is_rejected(db: FakeDB, body: dict, error: str) -> None:
    with pytest.raises(ns.NoticeError) as exc:
        _notice(db, **body)
    assert exc.value.message == error


def test_update_can_deactivate_and_dismissals_are_counted(db: FakeDB) -> None:
    notice = _notice(db)
    db.stores["users"]["1"] = {"dismissedNotices": {notice["id"]: "x"}}
    db.stores["users"]["2"] = {}

    updated = ns.update_notice(db, notice["id"], {"active": False}, "admin1")

    assert updated["active"] is False
    assert updated["title"] == "Hej"
    assert ns.dismissal_counts(db, [notice["id"]]) == {notice["id"]: 1}


def test_dismiss_route_rejects_permanent_notice(monkeypatch: pytest.MonkeyPatch, db: FakeDB) -> None:
    from types import SimpleNamespace

    from flask import Flask

    from routes import users_profile_routes as profile_routes

    permanent = _notice(db, kind="permanent")
    closable = _notice(db, kind="closable")
    db.stores["users"]["1"] = {"zwiftId": "1"}
    monkeypatch.setattr(profile_routes, "db", db)
    monkeypatch.setattr(profile_routes, "verify_user_token", lambda _r: {"uid": "auth1"})
    monkeypatch.setattr(
        profile_routes.UserService, "get_user_by_auth_uid", staticmethod(lambda _uid: SimpleNamespace(id="1", zwift_id="1")),
    )

    app = Flask(__name__)
    with app.test_request_context(f"/profile/notices/{permanent['id']}/dismiss", method="POST"):
        _resp, status = profile_routes.dismiss_profile_notice(permanent["id"])
    assert status == 400
    with app.test_request_context(f"/profile/notices/{closable['id']}/dismiss", method="POST"):
        _resp, status = profile_routes.dismiss_profile_notice(closable["id"])
    assert status == 200
    assert closable["id"] in db.stores["users"]["1"]["dismissedNotices"]


def test_second_dismissal_keeps_the_first(db: FakeDB) -> None:
    """Each dismissal updates only dismissedNotices.<id>, so earlier keys stay."""
    first = _notice(db, title="Første")
    second = _notice(db, title="Anden")
    db.stores["users"]["1"] = {"zwiftId": "1"}

    ns.dismiss_notice(db, "1", "1", first["id"])
    ns.dismiss_notice(db, "1", "1", second["id"])
    # A whole-map write would drop the first key; the update must not.
    assert db.stores["users"]["1"]["zwiftId"] == "1"

    assert set(db.stores["users"]["1"]["dismissedNotices"]) == {first["id"], second["id"]}
    assert ns.active_notices_for(db, "1", db.stores["users"]["1"]) == []


def test_missing_or_unknown_kind_is_treated_as_permanent(db: FakeDB) -> None:
    db.stores["notices"]["broken"] = {"title": "Uden type", "audience": "all", "active": True}
    db.stores["notices"]["odd"] = {"title": "Ukendt", "audience": "all", "active": True, "kind": "sometimes"}
    db.stores["users"]["1"] = {"zwiftId": "1"}

    kinds = {n["id"]: n["kind"] for n in ns.active_notices_for(db, "1", {})}
    assert kinds == {"broken": "permanent", "odd": "permanent"}
    with pytest.raises(ns.NoticeError) as exc:
        ns.dismiss_notice(db, "1", "1", "broken")
    assert exc.value.status_code == 400
