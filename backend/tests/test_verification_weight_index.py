"""Race-weight lookups for the admin verification lists must scan races once."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routes import verification as verification_routes  # noqa: E402


class Snap:
    def __init__(self, data, doc_id=None):
        self._data = data
        self.exists = data is not None
        self.id = doc_id

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class Ref:
    def __init__(self, doc_id):
        self.id = doc_id


class ZwiftIdQuery:
    def __init__(self, users, values):
        self.users = users
        self.values = {str(value) for value in values}

    def select(self, _fields):
        return self

    def stream(self):
        return [
            Snap(data, doc_id)
            for doc_id, data in self.users.items()
            if str(data.get("zwiftId") or "") in self.values
        ]


class FakeDb:
    def __init__(self, races, users=None):
        self.races = races
        self.users = users or {}
        self.race_streams = 0
        self.get_all_fields = None
        self._collection = None

    def collection(self, name):
        self._collection = name
        return self

    def document(self, doc_id):
        return Ref(doc_id)

    def stream(self):
        if self._collection != "races":
            raise AssertionError(self._collection)
        self.race_streams += 1
        return list(self.races)

    def get_all(self, refs, field_paths=None):
        self.get_all_fields = field_paths
        snaps = []
        for ref in refs:
            data = self.users.get(ref.id)
            snaps.append(Snap(data, ref.id) if data is not None else Snap(None, ref.id))
        return snaps

    def where(self, field, op, values):
        assert field == "zwiftId" and op == "in"
        return ZwiftIdQuery(self.users, values)


def _race(name, date, rows, doc_id):
    return Snap(
        {
            "name": name,
            "date": date,
            "results": {"A": rows},
        },
        doc_id,
    )


def test_latest_weighted_result_wins_and_races_are_scanned_once(monkeypatch):
    db = FakeDb([
        _race("Late", "2026-03-01T18:00:00Z", [
            {"zwiftId": "1", "finishTime": 100},
            {"zwiftId": "2", "weight": 72000, "finishTime": 90},
        ], "late"),
        _race("Early", "2026-01-01T18:00:00Z", [
            {"zwiftId": "1", "weightKg": 70, "finishTime": 100},
        ], "early"),
    ])
    monkeypatch.setattr(verification_routes, "db", db)
    verification_routes.clear_race_weight_index_cache()

    kept = verification_routes._resolve_latest_race_weight_for_rider("1", {})
    grams = verification_routes._resolve_latest_race_weight_for_rider("2", {})
    profile = verification_routes._resolve_latest_race_weight_for_rider(
        "3",
        {"zwiftProfile": {"weight": 68.4}},
    )
    again = verification_routes._resolve_latest_race_weight_for_rider("1", {})

    assert kept == (70.0, "Early", "2026-01-01T18:00:00Z")
    assert grams == (72.0, "Late", "2026-03-01T18:00:00Z")
    assert profile == (68.4, None, None)
    assert again == kept
    assert db.race_streams == 1

    verification_routes.clear_race_weight_index_cache()
    verification_routes._resolve_latest_race_weight_for_rider("1", {})
    assert db.race_streams == 2


def test_finisher_lookup_reads_finishers_only():
    db = FakeDb([], users={
        "10": {
            "zwiftId": "10",
            "registration": {"status": "complete"},
            "verification": {"status": "none"},
        },
        "auth-uid": {
            "zwiftId": "20",
            "registration": {"status": "complete"},
            "verification": {"status": "pending"},
        },
        "99": {
            "zwiftId": "99",
            "registration": {"status": "complete"},
            "verification": {"status": "none"},
        },
    })
    verification_routes.db = db
    try:
        users = verification_routes._load_users_for_finisher_ids({"10", "20", "missing"})
    finally:
        verification_routes.db = None

    assert {user.id for user in users} == {"10", "auth-uid"}
    assert db.get_all_fields == ["zwiftId", "registration", "verification"]
