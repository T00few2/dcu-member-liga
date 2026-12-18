"""Claims and cached values shared by all servers (services/shared_state.py)."""
from __future__ import annotations

import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from google.api_core import exceptions as gexc

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import shared_state as ss  # noqa: E402


class FakeFirestore:
    """Documents with update times and Firestore's write preconditions."""

    def __init__(self):
        self.docs: dict[tuple[str, str], tuple[dict, int]] = {}
        self.clock = 0
        self.lock = threading.Lock()
        self.after_read = lambda: None

    def collection(self, name):
        return _Collection(self, name)

    def write_option(self, *, last_update_time):
        return last_update_time


class _Collection:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def document(self, doc_id):
        return _Ref(self.db, (self.name, doc_id))


class _Result:
    def __init__(self, update_time):
        self.update_time = update_time


class _Snap:
    def __init__(self, stored):
        self.exists = stored is not None
        self._data, self.update_time = stored or (None, None)

    def to_dict(self):
        return dict(self._data) if self.exists else None


class _Ref:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def get(self):
        snap = _Snap(self.db.docs.get(self.path))
        self.db.after_read()
        return snap

    def _write(self, data):
        self.db.clock += 1
        self.db.docs[self.path] = (data, self.db.clock)
        return _Result(self.db.clock)

    def create(self, data):
        with self.db.lock:
            if self.path in self.db.docs:
                raise gexc.AlreadyExists("exists")
            return self._write(dict(data))

    def update(self, data, option=None):
        with self.db.lock:
            if self.path not in self.db.docs:
                raise gexc.NotFound("missing")
            old, at = self.db.docs[self.path]
            if option is not None and option != at:
                raise gexc.FailedPrecondition("changed")
            return self._write({**old, **data})

    def set(self, data):
        with self.db.lock:
            return self._write(dict(data))


@pytest.fixture(autouse=True)
def _fresh():
    ss.clear_local()
    yield
    ss.clear_local()


def test_a_claim_is_exclusive_until_released_or_run_out():
    db = FakeFirestore()
    first = ss.try_claim(db, "job", hold_seconds=90, now=1000)
    assert first and ss.last_started(db, "job") == 1000
    assert ss.try_claim(db, "job", hold_seconds=90, now=1089) is None
    ss.release(db, first)
    assert ss.try_claim(db, "job", hold_seconds=90, now=1089)
    # That one is never released (its server died): the next gets it when it runs out.
    assert ss.try_claim(db, "job", hold_seconds=90, now=1178) is None
    assert ss.try_claim(db, "job", hold_seconds=90, now=1179)


def test_the_interval_counts_from_the_start_also_after_release():
    db = FakeFirestore()
    ss.release(db, ss.try_claim(db, "job", hold_seconds=90, min_interval=30, now=1000))
    assert ss.try_claim(db, "job", hold_seconds=90, min_interval=30, now=1029) is None
    assert ss.try_claim(db, "job", hold_seconds=90, min_interval=30, now=1030)


def test_a_late_release_never_frees_another_servers_claim():
    db = FakeFirestore()
    slow = ss.try_claim(db, "job", hold_seconds=90, now=1000)
    assert ss.try_claim(db, "job", hold_seconds=90, now=1100)  # `slow` ran out
    ss.release(db, slow)
    assert ss.try_claim(db, "job", hold_seconds=90, now=1101) is None


@pytest.mark.parametrize("existing", [False, True])
def test_only_one_of_many_simultaneous_servers_wins(existing):
    servers = 40
    db = FakeFirestore()
    if existing:
        ss.release(db, ss.try_claim(db, "job", hold_seconds=1, now=1))
    # Everybody reads before anybody writes: the worst case.
    everybody_has_read = threading.Barrier(servers)
    db.after_read = everybody_has_read.wait
    with ThreadPoolExecutor(servers) as pool:
        claims = list(pool.map(lambda _i: ss.try_claim(db, "job", hold_seconds=90, now=1000), range(servers)))
    assert sum(c is not None for c in claims) == 1


def test_firestore_errors_are_raised_not_hidden():
    db = FakeFirestore()

    def broken():
        raise gexc.ServiceUnavailable("down")

    db.after_read = broken
    with pytest.raises(gexc.ServiceUnavailable):
        ss.try_claim(db, "job", hold_seconds=90)
    with pytest.raises(gexc.ServiceUnavailable):
        ss.cached(db, "k", 60, lambda: 1)


def test_one_server_builds_and_the_others_read(monkeypatch):
    db, builds, now = FakeFirestore(), [], [1000.0]
    monkeypatch.setattr(ss.time, "time", lambda: now[0])

    def build():
        builds.append(1)
        return [{"name": "Ærø", "n": len(builds)}]

    for _server in range(5):
        ss.clear_local()  # a new server has no copy of its own
        assert ss.cached(db, "k", 60, build) == [{"name": "Ærø", "n": 1}]
    assert len(builds) == 1
    now[0] += 61
    ss.clear_local()
    assert ss.cached(db, "k", 60, build)[0]["n"] == 2


def test_while_one_server_rebuilds_the_others_use_the_old_value(monkeypatch):
    db, now = FakeFirestore(), [1000.0]
    monkeypatch.setattr(ss.time, "time", lambda: now[0])
    ss.cached(db, "k", 60, lambda: "old")
    now[0] += 61
    ss.clear_local()
    assert ss.try_claim(db, "cache:k", hold_seconds=60)  # another server is building
    assert ss.cached(db, "k", 60, lambda: pytest.fail("must not build")) == "old"
    # A value that ran out long ago is not shown, e.g. last week's riders at the next race.
    now[0] += 7 * 86400
    ss.clear_local()
    assert ss.try_claim(db, "cache:k", hold_seconds=60)
    assert ss.cached(db, "k", 60, lambda: "new") == "new"


def test_a_failed_build_frees_the_claim():
    db = FakeFirestore()
    with pytest.raises(ValueError):
        ss.cached(db, "k", 60, lambda: (_ for _ in ()).throw(ValueError("x")))
    assert ss.cached(db, "k", 60, lambda: "ok") == "ok"


def test_forget_makes_the_next_call_build_a_new_value():
    db = FakeFirestore()
    builds = []
    ss.cached(db, "k", 300, lambda: builds.append(1) or len(builds), keep_local=False)
    assert ss.cached(db, "k", 300, lambda: builds.append(1) or len(builds), keep_local=False) == 1
    ss.forget(db, "k", now=time.time() - 1)  # a moment ago (Windows' clock can repeat a value)
    assert ss.cached(db, "k", 300, lambda: builds.append(1) or len(builds), keep_local=False) == 2
    assert ss.cached(db, "k", 300, lambda: builds.append(1) or len(builds), keep_local=False) == 2


def test_without_local_copies_forget_reaches_every_server():
    db = FakeFirestore()
    ss.cached(db, "k", 300, lambda: "old", keep_local=False)
    ss.forget(db, "k")  # on another server: this one keeps no copy of its own to miss it
    assert ss.cached(db, "k", 300, lambda: "new", keep_local=False) == "new"


def test_a_value_built_before_a_forget_is_not_stored():
    db = FakeFirestore()
    ss.cached(db, "k", 300, lambda: "old", keep_local=False)
    ss.forget(db, "k", now=1)  # ran out long ago, so the next call rebuilds

    def build_while_a_rider_changes():
        ss.forget(db, "k")  # an admin moves a rider while this server reads the riders
        return "built from old data"

    assert ss.cached(db, "k", 300, build_while_a_rider_changes, keep_local=False) == "built from old data"
    assert ss.cached(db, "k", 300, lambda: "fresh", keep_local=False) == "fresh"
