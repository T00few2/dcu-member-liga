"""Account takeover guards: signup and Zwift/Strava linking, plus the normal flows they must keep."""

from __future__ import annotations

import datetime
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from firebase_admin import firestore

from routes import integration
from routes import users_profile_routes as profile_routes
from services import zwift_tokens
from tests.test_zwift_signin import PROFILE, env  # noqa: F401  (fixture)

RIDER = str(PROFILE["id"])


@pytest.fixture
def app(env, monkeypatch):  # noqa: F811
    """Both blueprints' handlers on one fake database, with a switchable logged-in user."""
    session = {"uid": None, "email": None}

    class Transaction:
        def set(self, ref, data, merge=False):
            ref.set(data, merge=merge)

    env.db.transaction = lambda: Transaction()
    # Replace the route module's reference, never the shared firestore module: other test files
    # stub that one, and patching a stub's attribute breaks it for them.
    monkeypatch.setattr(profile_routes, "firestore", SimpleNamespace(
        transactional=lambda fn: fn, SERVER_TIMESTAMP=firestore.SERVER_TIMESTAMP))
    verify = lambda _r: {"uid": session["uid"], "email": session["email"]}  # noqa: E731
    monkeypatch.setattr(integration, "verify_user_token", verify)
    monkeypatch.setattr(profile_routes, "verify_user_token", verify)

    def by_uid(uid):
        doc_id = zwift_tokens.resolve_user_doc_id_from_auth_uid(uid)
        snap = env.db.collection("users").document(doc_id).get()
        return SimpleNamespace(id=snap.id, to_dict=snap.to_dict) if snap.exists else None

    monkeypatch.setattr(profile_routes, "UserService", SimpleNamespace(get_user_by_auth_uid=by_uid))
    monkeypatch.setattr(profile_routes, "get_policy_meta", lambda _db: {
        profile_routes.POLICY_DATA_POLICY: {"requiredVersion": "1"},
        profile_routes.POLICY_PUBLIC_RESULTS: {"requiredVersion": "1"}})
    monkeypatch.setattr(profile_routes, "ensure_drop_level_fields", lambda _id, prof: prof)
    monkeypatch.setattr(profile_routes, "_enrich_user_with_zwiftracing", lambda *_a: True)
    monkeypatch.setattr(profile_routes.division_queue, "safe_enqueue", lambda *a, **k: None)

    strava = SimpleNamespace(
        calls=[],
        build_authorize_url=lambda state: f"https://strava.test/auth?state={state}",
    )

    def exchange(code):
        strava.calls.append(code)
        if code == "bad":
            return 400, {}
        return 200, {"athlete": {"id": 77}, "access_token": "a", "refresh_token": "r", "expires_at": 1}

    strava.exchange_code_for_tokens = exchange
    monkeypatch.setattr(integration, "strava_service", strava)
    env.strava = strava

    def login(uid, email=None):
        session.update(uid=uid, email=email or f"{uid}@example.com")

    env.login = login
    return env


def _call(app, handler, path, body=None):
    with app.app.test_request_context(path, method="POST", json=body or {}):
        resp = handler()
    resp, status = resp
    return resp.get_json(), status


def _start(app, provider):
    handler = {"zwift": integration.zwift_login_post, "strava": integration.strava_login_post}[provider]
    data, status = _call(app, handler, f"/{provider}/login")
    assert status == 200
    return parse_qs(urlparse(data["url"]).query)["state"][0]


def _callback(app, provider, state, code="good"):
    handler = {"zwift": integration.zwift_callback, "strava": integration.strava_callback}[provider]
    with app.app.test_request_context(f"/{provider}/callback?code={code}&state={state}"):
        resp = handler()
    url = urlparse(resp.headers["Location"])
    assert url.path == "/register"
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert params == {provider: "confirm", "state": state, "code": code}
    return {"state": params["state"], "code": params["code"]}


def _confirm(app, provider, body):
    handler = {"zwift": integration.zwift_confirm, "strava": integration.strava_confirm}[provider]
    return _call(app, handler, f"/{provider}/confirm", body)


def _link(app, provider):
    return _confirm(app, provider, _callback(app, provider, _start(app, provider)))


def _signup(app, **over):
    body = {"name": "Anna", "club": "DCU Klub", "trainer": "Kickr", "acceptedCoC": True,
            "acceptedDataPolicy": True, "acceptedPublicResults": True,
            "dataPolicyVersion": "1", "publicResultsConsentVersion": "1", **over}
    return _call(app, profile_routes.signup, "/signup", body)


def _registered_victim(app):
    app.db.collection("users").document(RIDER).set({
        "zwiftId": RIDER, "authUid": "victim", "name": "Victim", "email": "v@x.dk", "emailVerified": True,
        "registration": {"status": "complete"},
        "connections": {"zwift": {"connected": True, "profileId": PROFILE["id"]}, "strava": {"athlete_id": 1}}})
    app.db.collection("auth_mappings").document("victim").set({"zwiftId": RIDER})
    return app.db.doc("users", RIDER)


# --- Normal flows -----------------------------------------------------------


def test_new_google_rider_registers_with_draft_zwift_and_strava(app):
    app.login("google-1")
    assert _signup(app, draft=True)[1] == 200
    assert _link(app, "zwift") == ({"status": "connected"}, 200)
    assert _link(app, "strava") == ({"status": "connected"}, 200)
    assert app.db.doc("strava_tokens", "google-1")["athlete_id"] == 77
    assert _signup(app, draft=True)[1] == 200  # saving again must not lose the connections

    data, status = _signup(app)
    assert status == 200, data
    user = app.db.doc("users", RIDER)
    assert user["authUid"] == "google-1"
    assert user["registration"]["status"] == "complete"
    assert user["connections"]["zwift"]["profileId"] == PROFILE["id"]
    assert user["connections"]["strava"]["athlete_id"] == 77
    assert app.db.doc("users", "google-1") is None
    assert app.db.doc("auth_mappings", "google-1")["zwiftId"] == RIDER


def test_registered_rider_can_still_edit_their_profile(app):
    _registered_victim(app)
    app.login("victim", "v@x.dk")
    data, status = _signup(app, name="New Name")
    assert status == 200, data
    assert app.db.doc("users", RIDER)["name"] == "New Name"


def test_rider_who_switched_google_account_keeps_their_profile(app):
    _registered_victim(app)
    app.login("victims-new-google")
    _link(app, "zwift")
    _link(app, "strava")
    data, status = _signup(app)
    assert status == 200, data
    assert app.db.doc("users", RIDER)["authUid"] == "victims-new-google"


# --- Attacks ----------------------------------------------------------------


def test_draft_signup_cannot_touch_another_riders_profile(app):
    before = _registered_victim(app)
    app.login("attacker")
    _, status = _signup(app, draft=True, zwiftId=RIDER)
    assert status == 200
    assert app.db.doc("users", RIDER) == before
    assert "zwiftId" not in app.db.doc("auth_mappings", "attacker")
    assert zwift_tokens.resolve_user_doc_id_from_auth_uid("attacker") == "attacker"


def test_leftover_unproven_zwift_id_cannot_claim_a_profile(app):
    """A zwiftId on the caller's own doc is not proof; only the Zwift login is."""
    before = _registered_victim(app)
    app.db.collection("users").document("attacker").set({
        "authUid": "attacker", "zwiftId": RIDER,
        "connections": {"zwift": {"connected": True, "profileId": 999}, "strava": {"athlete_id": 2}}})
    app.login("attacker")
    data, status = _signup(app)
    assert status == 409
    assert data["code"] == "zwift_profile_taken"
    assert app.db.doc("users", RIDER) == before


@pytest.mark.parametrize("provider", ["zwift", "strava"])
def test_link_started_by_someone_else_is_refused(app, provider):
    app.login("attacker")
    callback = _callback(app, provider, _start(app, provider))
    assert app.db.doc("users", "attacker") is None  # the callback alone links nothing

    app.login("victim")
    assert _confirm(app, provider, callback) == ({"status": "mismatch"}, 403)
    # The state is spent, so the attacker cannot finish it either.
    app.login("attacker")
    assert _confirm(app, provider, callback) == ({"status": "expired"}, 410)
    assert app.db.doc("users", "attacker") is None
    assert app.db.doc("users", "victim") is None
    assert app.strava.calls == []


@pytest.mark.parametrize("provider", ["zwift", "strava"])
def test_confirm_rejects_old_state_missing_code_and_bad_code(app, provider):
    app.login("u1")
    assert _confirm(app, provider, {"state": "x"})[1] == 400

    callback = _callback(app, provider, _start(app, provider))
    ref = app.db.collection(f"{provider}_oauth_states").document(callback["state"])
    ref.update({"createdAt": datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=11)})
    assert _confirm(app, provider, callback) == ({"status": "expired"}, 410)

    bad = _callback(app, provider, _start(app, provider), code="bad")
    assert _confirm(app, provider, bad) == ({"status": "error"}, 502)
    assert app.db.doc("users", "u1") is None


def test_signin_state_cannot_be_used_to_connect(app):
    with app.app.test_request_context("/auth/zwift/start", method="POST", json={}):
        integration.zwift_signin_start()
    app.login("u1")
    state = app.zwift.authorize_calls[-1]
    assert _confirm(app, "zwift", {"state": state, "code": "good"}) == ({"status": "mismatch"}, 403)


# --- Old logins, drafts and cancelled links ---------------------------------


def test_old_login_loses_access_after_the_rider_switched(app):
    _registered_victim(app)
    app.login("new-login")
    _link(app, "zwift")
    _link(app, "strava")
    assert _signup(app)[1] == 200
    after_switch = app.db.doc("users", RIDER)

    # "victim" is now the previous login; its auth_mappings entry still points at the profile.
    assert app.db.doc("auth_mappings", "victim")["zwiftId"] == RIDER
    app.login("victim", "v@x.dk")
    assert zwift_tokens.resolve_user_doc_id_from_auth_uid("victim") == "victim"
    assert _signup(app, name="Taken back")[1] == 400
    assert _link(app, "strava")[1] == 200  # lands on the old login's own doc
    assert app.db.doc("users", RIDER) == after_switch
    assert zwift_tokens.resolve_user_doc_id_from_auth_uid("new-login") == RIDER

    # Logging in to the Zwift account is proof, so the rider can still switch back.
    assert _link(app, "zwift")[1] == 200
    assert _signup(app)[1] == 200
    assert app.db.doc("users", RIDER)["authUid"] == "victim"


def test_user_service_ignores_a_previous_logins_mapping(app, monkeypatch):
    from services import user_service
    monkeypatch.setattr(user_service, "db", app.db)
    _registered_victim(app)
    app.db.collection("auth_mappings").document("old").set({"zwiftId": RIDER})
    assert user_service.UserService.get_user_by_auth_uid("old") is None
    assert user_service.UserService.get_user_by_auth_uid("victim").id == RIDER
    # Profiles from before authUid existed keep working through their mapping.
    app.db.collection("users").document("55").set({"name": "Legacy"})
    app.db.collection("auth_mappings").document("legacy").set({"zwiftId": "55"})
    assert user_service.UserService.get_user_by_auth_uid("legacy").id == "55"
    assert zwift_tokens.resolve_user_doc_id_from_auth_uid("legacy") == "55"


def test_draft_keeps_the_connected_zwift_id(app):
    app.login("google-1")
    _link(app, "zwift")
    assert _signup(app, draft=True)[1] == 200
    assert app.db.doc("users", "google-1")["zwiftId"] == RIDER


@pytest.mark.parametrize("provider", ["zwift", "strava"])
@pytest.mark.parametrize("query,status", [
    ("error=access_denied", "cancelled"), ("error=server_error", "error"),
    ("code=c&state=unknown", "expired"), ("state=x", "error")])
def test_failed_callback_returns_to_the_app(app, provider, query, status):
    handler = {"zwift": integration.zwift_callback, "strava": integration.strava_callback}[provider]
    with app.app.test_request_context(f"/{provider}/callback?{query}"):
        resp = handler()
    assert resp.status_code == 302
    assert resp.headers["Location"] == f"https://front.test/register?{provider}={status}"
