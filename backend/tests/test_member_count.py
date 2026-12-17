"""The public member count is counted by Firestore, not by reading every member."""
from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

import pytest
from flask import Flask

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routes import users_stats_routes as stats  # noqa: E402


def test_member_count_uses_an_aggregation_and_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    db = MagicMock()
    query = db.collection.return_value.where.return_value
    query.count.return_value.get.return_value = [[MagicMock(value=853)]]
    query.stream.side_effect = AssertionError("must not read every member")
    monkeypatch.setattr(stats, "db", db)
    monkeypatch.setattr(stats, "_member_count_cache", {"value": None, "at": 0.0})

    app = Flask(__name__)
    with app.test_request_context("/public/member-count"):
        for _ in range(2):
            response, status = stats.get_public_member_count()
            assert status == 200 and response.get_json() == {"memberCount": 853}
    db.collection.return_value.where.assert_called_once_with("registration.status", "==", "complete")
