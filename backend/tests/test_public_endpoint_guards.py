"""Guards on open endpoints: the Zwift webhook, /consents and the caller's IP address."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from routes import integration
from routes import users_profile_routes as profile_routes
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


def test_activity_cannot_be_moved_to_another_rider(hook):
    hook.db.collection("zwift_activities").document(ACTIVITY).set({"userId": "someone-else"})
    assert hook.send() == 204
    assert hook.fetched == []
    assert hook.db.doc("zwift_activities", ACTIVITY)["userId"] == "someone-else"


def test_bad_or_oversized_events_are_refused(hook):
    assert hook.send(notificationId="a/b/c") == 400
    assert hook.send(notificationId=None) == 400
    assert hook.send(metadata={"x": "y" * 30_000}) == 413
    with hook.app.test_request_context("/zwift/webhook", method="POST", json=["list"]):
        assert integration.zwift_webhook()[1] == 400


def test_race_night_burst_is_not_limited(hook, monkeypatch):
    monkeypatch.setattr(integration, "allow", rate_limit.allow)
    monkeypatch.setattr(rate_limit, "_hits", rate_limit.defaultdict(rate_limit.deque))
    assert {hook.send(notificationId=f"n{i}") for i in range(150)} == {204}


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
