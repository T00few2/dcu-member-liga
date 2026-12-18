"""The rider list is shared between servers and refreshed after changes people wait to see."""
from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

import pytest
from flask import Flask

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routes import users_stats_routes  # noqa: E402
from routes.users import users_bp  # noqa: E402


def test_every_refresh_endpoint_exists():
    # A renamed route would otherwise stop refreshing the list without anyone noticing.
    os.environ.setdefault("CI", "true")
    from main import app

    endpoints = {rule.endpoint for rule in app.url_map.iter_rules() if "POST" in rule.methods}
    assert users_stats_routes.REFRESH_PARTICIPANTS_ENDPOINTS <= endpoints


@pytest.fixture
def app(monkeypatch) -> Flask:
    application = Flask(__name__)
    application.register_blueprint(users_bp)

    @application.route("/signup-test", methods=["POST", "GET"], endpoint="users.signup_test")
    def _signup():
        from flask import request
        return ("", int(request.args.get("status", "200")))

    monkeypatch.setattr(users_stats_routes, "REFRESH_PARTICIPANTS_ENDPOINTS", frozenset({"users.signup_test"}))
    monkeypatch.setattr(users_stats_routes, "db", MagicMock())
    return application


@pytest.mark.parametrize("method, status, refreshed", [
    ("POST", 200, True),
    ("POST", 400, False),
    ("GET", 200, False),
])
def test_the_list_is_refreshed_only_after_a_successful_change(app, monkeypatch, method, status, refreshed):
    forgotten = []
    monkeypatch.setattr(users_stats_routes.shared_state, "forget", lambda _db, key: forgotten.append(key))
    app.test_client().open(f"/signup-test?status={status}", method=method)
    assert forgotten == (["participants"] if refreshed else [])


def test_a_failed_refresh_does_not_fail_the_saved_change(app, monkeypatch):
    def broken(_db, _key):
        raise RuntimeError("Firestore unavailable")

    monkeypatch.setattr(users_stats_routes.shared_state, "forget", broken)
    assert app.test_client().post("/signup-test").status_code == 200


def test_rows_are_cut_to_the_requested_limit(monkeypatch):
    monkeypatch.setattr(
        users_stats_routes.shared_state, "cached", lambda *_a, **_k: [{"zwiftId": str(i)} for i in range(5)]
    )
    assert [r["zwiftId"] for r in users_stats_routes._participant_rows(3)] == ["0", "1", "2"]
