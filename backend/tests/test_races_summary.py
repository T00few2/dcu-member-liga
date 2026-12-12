"""GET /races?summary=1 leaves out embedded result data.

Run with:
  pytest backend/tests/test_races_summary.py -v
"""
from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock

from flask import Flask
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from authz import AuthzError  # noqa: E402
from routes import races  # noqa: E402


def _doc(doc_id: str, data: dict) -> MagicMock:
    doc = MagicMock()
    doc.id = doc_id
    doc.to_dict.return_value = dict(data)
    return doc


@pytest.fixture
def client(monkeypatch):
    race = {
        "name": "Stage 1",
        "date": "2026-12-01T19:00",
        "resultsPhase": "finalized",
        "eventSecret": "s3cret",
        "results": {"A": [{"zwiftId": "1"}]},
        "finishAudit": {"A": {}},
        "veloChanges": {"1": 10},
    }
    db = MagicMock()
    db.collection.return_value.order_by.return_value.stream.side_effect = lambda: [_doc("r1", race)]
    monkeypatch.setattr(races, "db", db)

    def no_token(_req):
        raise AuthzError("no token", 401)

    monkeypatch.setattr(races, "verify_user_token", no_token)
    app = Flask(__name__)
    app.register_blueprint(races.races_bp)
    return app.test_client()


def test_full_list_keeps_results(client):
    [race] = client.get("/races").get_json()["races"]
    assert race["results"] == {"A": [{"zwiftId": "1"}]}
    assert "eventSecret" not in race


def test_summary_drops_result_fields_only(client):
    [race] = client.get("/races?summary=1").get_json()["races"]
    for field in races.RACE_RESULT_FIELDS:
        assert field not in race
    assert race["resultsPhase"] == "finalized"
    assert race["name"] == "Stage 1"
    assert "eventSecret" not in race
