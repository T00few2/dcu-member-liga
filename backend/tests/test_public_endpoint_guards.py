"""Guards on open endpoints: the Zwift webhook, /consents and the caller's IP address."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from routes import integration
from routes import users_profile_routes as profile_routes
from services.dual_recording.activity_resolver import _iter_activities_for_user_ids
from tests.test_zwift_signin import env  # noqa: F401  (fixture)
from utils import rate_limit

USER = "0b7c3b1e-1111-4222-8333-444455556666"
ACTIVITY = "1234567890123456789"


@pytest.fixture
def hook(env, monkeypatch):  # noqa: F811
    fetched = []

    def get_user_activity(activity_id, _token):
        fetched.append(activity_id)
        return {"activityId": activity_id}

    env.zwift.get_user_activity = get_user_activity
    # Other test files replace firebase_admin with a stub, so bring our own ArrayUnion.
    monkeypatch.setattr(integration, "firestore", SimpleNamespace(
        SERVER_TIMESTAMP=integration.firestore.SERVER_TIMESTAMP, ArrayUnion=list))
    monkeypatch.setattr(integration, "get_valid_access_token", lambda *_a: "token")
    monkeypatch.setattr(integration, "_try_link_and_verify_activity", lambda *_a: None)
    env.db.collection("zwift_tokens").document("42").set({"zwiftUserId": USER})
    env.db.collection("users").document("42").set({"zwiftId": "42"})

    def send(**over):
        payload = {"notificationId": "0b7c3b1e-9999-4222-8333-444455556666", "notificationType": "ActivitySaved",
                   "userId": USER, "activityId": ACTIVITY, "metadata": {}, **over}
        with env.app.test_request_context("/zwift/webhook", method="POST", json=payload):
            return integration.zwift_webhook()[1]

    env.send, env.fetched = send, fetched
    return env


def test_real_activity_event_is_fetched_and_stored(hook):
    assert hook.send() == 204
    assert hook.fetched == [ACTIVITY]
    assert hook.db.doc("zwift_activities", ACTIVITY)["userId"] == USER
    assert hook.send() == 204  # Zwift may send the same event again
    assert len(hook.fetched) == 2


@pytest.mark.parametrize("activity_id", ["1/../subscribe", "12?x=1", "abc", "9" * 40, "١٢٣", {"a": 1}])
def test_odd_activity_id_never_reaches_zwift(hook, activity_id):
    assert hook.send(activityId=activity_id) == 204
    assert hook.fetched == []


def test_second_rider_is_linked_without_replacing_the_first(hook):
    hook.db.collection("zwift_activities").document(ACTIVITY).set({"userId": "first-rider"})
    assert hook.send() == 204
    stored = hook.db.doc("zwift_activities", ACTIVITY)
    assert stored["userId"] == "first-rider"
    assert stored["otherUserIds"] == [USER]
    for rider in ("first-rider", USER):
        assert [d.id for d in _iter_activities_for_user_ids(hook.db, [rider])] == [ACTIVITY]
    assert list(_iter_activities_for_user_ids(hook.db, ["nobody"])) == []


def test_rider_zwift_refuses_is_not_linked(hook):
    hook.db.collection("zwift_activities").document(ACTIVITY).set({"userId": "first-rider"})
    hook.zwift.get_user_activity = lambda *_a: None
    assert hook.send() == 204
    assert hook.db.doc("zwift_activities", ACTIVITY) == {"userId": "first-rider"}


def test_bad_or_oversized_events_are_refused(hook):
    assert hook.send(notificationId="a/b/c") == 400
    assert hook.send(notificationId=None) == 400
    assert hook.send(metadata={"x": "y" * 30_000}) == 413
    with hook.app.test_request_context("/zwift/webhook", method="POST", json=["list"]):
        assert integration.zwift_webhook()[1] == 400


def test_race_night_burst_is_not_limited(hook, monkeypatch):
    monkeypatch.setattr(integration, "allow", rate_limit.allow)
    monkeypatch.setattr(rate_limit, "_hits", rate_limit.defaultdict(rate_limit.deque))
    # 100 events a minute from 20 riders, and 14 for one of them, is more than Zwift has ever sent.
    assert {hook.send(notificationId=f"n{i}", userId=f"rider-{i % 20}") for i in range(100)} == {204}
    assert {hook.send(notificationId=f"m{i}", userId="rider-1") for i in range(9)} == {204}


def test_flood_for_one_rider_is_stopped_before_zwift_is_called(hook, monkeypatch):
    monkeypatch.setattr(integration, "allow", rate_limit.allow)
    monkeypatch.setattr(rate_limit, "_hits", rate_limit.defaultdict(rate_limit.deque))
    answers = [hook.send(notificationId=f"n{i}") for i in range(40)]
    assert answers == [204] * 20 + [429] * 20
    assert len(hook.fetched) == 20
    assert hook.send(userId="another-rider") == 204


def test_huge_body_is_refused_without_being_read(hook):
    class Unreadable:
        def read(self, *_a):
            raise AssertionError("body was read")

        readline = readinto = read

    with hook.app.test_request_context("/zwift/webhook", method="POST", environ_overrides={
            "CONTENT_LENGTH": "30000000", "wsgi.input": Unreadable()}):
        assert integration.zwift_webhook()[1] == 413


def test_idle_callers_are_forgotten(monkeypatch):
    monkeypatch.setattr(rate_limit, "_MAX_KEYS", 2)
    now = rate_limit.time.monotonic()
    old = rate_limit.deque([now - 4000])
    monkeypatch.setattr(rate_limit, "_hits", rate_limit.defaultdict(
        rate_limit.deque, {"a": old, "b": old, "c": rate_limit.deque([now])}))
    assert rate_limit.allow("d", 1, 60)
    assert set(rate_limit._hits) == {"c", "d"}


@pytest.mark.parametrize("header,expected", [
    ("203.0.113.7", "203.0.113.7"), ("1.1.1.1, 203.0.113.7", "203.0.113.7"),
    ("2001:db8::1", "2001:db8::1"), ("", "10.0.0.9")])
def test_client_ip_ignores_what_the_caller_claims(header, expected):
    with Flask(__name__).test_request_context(
            headers={"X-Forwarded-For": header} if header else {}, environ_base={"REMOTE_ADDR": "10.0.0.9"}):
        assert rate_limit.client_ip() == expected


def _consent(env, monkeypatch, uid):  # noqa: F811
    monkeypatch.setattr(profile_routes, "verify_user_token", lambda _r: {"uid": uid})
    monkeypatch.setattr(profile_routes, "get_policy_meta", lambda _db: {
        profile_routes.POLICY_DATA_POLICY: {"requiredVersion": "2"},
        profile_routes.POLICY_PUBLIC_RESULTS: {"requiredVersion": "2"}})

    def by_uid(user_uid):
        for (coll, doc_id), (data, _ts) in env.db.store.items():
            if coll == "users" and data.get("authUid") == user_uid:
                return SimpleNamespace(id=doc_id)
        return None

    monkeypatch.setattr(profile_routes, "UserService", SimpleNamespace(get_user_by_auth_uid=by_uid))
    body = {"acceptedDataPolicy": True, "dataPolicyVersion": "2",
            "acceptedPublicResults": True, "publicResultsConsentVersion": "2"}
    with env.app.test_request_context("/consents", method="POST", json=body):
        return profile_routes.update_consents()[1]


@pytest.mark.parametrize("status", ["complete", "draft"])
def test_consents_are_saved_without_changing_registration(env, monkeypatch, status):  # noqa: F811
    env.db.collection("users").document("42").set(
        {"authUid": "u1", "registration": {"status": status, "cocAccepted": True, "dataPolicy": {"version": "1"}}})
    assert _consent(env, monkeypatch, "u1") == 200
    registration = env.db.doc("users", "42")["registration"]
    assert registration["status"] == status
    assert registration["cocAccepted"] is True
    assert registration["dataPolicy"]["version"] == "2"
    assert registration["publicResultsConsent"]["version"] == "2"


def test_consents_do_not_create_a_profile(env, monkeypatch):  # noqa: F811
    assert _consent(env, monkeypatch, "nobody") == 404
    assert env.db.doc("users", "nobody") is None
