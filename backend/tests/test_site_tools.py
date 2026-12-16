"""General read access for the Discord help bot: public site data, site source, and the bounded tool loop."""
from __future__ import annotations

import io
import json
import os
import sys
import tarfile
from types import SimpleNamespace

import pytest
from flask import Flask, jsonify, request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.division_agent import chat  # noqa: E402
from services.division_agent import site_tools as st  # noqa: E402
from tests.test_discord_chat import FakeClaude, _reply, _tool  # noqa: E402

RACES = {"races": [
    {"id": "r1", "name": "Stage 1", "eventSecret": "s3cr3t", "raceGroups": [{"sprints": [{"name": "Box Hill"}]}],
     "results": {"1. Division": [{"zwiftId": "1", "name": "Anna", "totalPoints": 25, "flaggedSandbagging": True},
                                 {"zwiftId": "2", "name": "Bo", "totalPoints": 10}]}},
    {"id": "r2", "name": "Stage 2", "results": {}},
]}


@pytest.fixture
def app():
    a = Flask(__name__)
    seen = a.config["SEEN"] = []

    @a.get("/races")
    def races():
        """All races.

        More text."""
        seen.append(dict(request.headers))
        return jsonify(RACES)

    @a.get("/members")
    def members():
        return jsonify({"message": "no"}), 401

    @a.get("/huge")
    def huge():
        return jsonify({"rows": [{"text": "x" * 500, "n": i} for i in range(200)]})

    @a.get("/admin/users")
    def admin_users():
        seen.append("admin")
        return jsonify({"users": ["secret"]})

    @a.post("/write")
    def write():
        return jsonify({})

    return a


def test_endpoints_come_from_the_running_app_without_private_ones(app):
    assert st.site_data({}, app=app) == {"endpoints": ["/huge", "/members", "/races - All races."]}


@pytest.mark.parametrize("path", ["/admin/users", "admin/users", "//admin/users", "/%61dmin/users",
                                  "/races/../admin/users", "/strava/login", "/bot/pending", "https://x.dk/"])
def test_private_paths_are_never_called(app, path):
    assert "error" in st.site_data({"path": path}, app=app)
    assert app.config["SEEN"] == []


def test_data_is_read_as_a_logged_out_visitor_and_cleaned(app):
    with app.test_request_context("/bot/ask", headers={"X-Bot-Token": "t", "Authorization": "Bearer b"}):
        out = st.site_data({"path": "/races"})
    [headers] = app.config["SEEN"]
    assert not {"X-Bot-Token", "Authorization"} & set(headers)
    assert "s3cr3t" not in json.dumps(out) and "flagged" not in json.dumps(out)
    assert "logged-in" in st.site_data({"path": "/members"}, app=app)["error"]
    assert "error" in st.site_data({"path": "/races"})  # outside the app


def test_select_find_and_mine(app):
    def read(**args):
        return st.site_data({"path": "/races", **args}, zwift_id="1", app=app)

    assert read(select="races/*/id,name")["data"] == [{"id": "r1", "name": "Stage 1"}, {"id": "r2", "name": "Stage 2"}]
    assert read(select="races/name=stage 1/raceGroups/0/sprints/*/name")["data"] == [["Box Hill"]]
    assert read(select="races/9/name")["data"] is None
    assert read(find="ann")["records"][0]["record"]["name"] == "Anna"
    # The rider's own rows, without who they are.
    assert read(mine=True) == {"matches": 1, "records": [
        {"at": "/races/0/results/1. Division/0", "record": {"totalPoints": 25}}]}
    assert "error" in st.site_data({"path": "/races", "mine": True}, app=app)


def test_a_large_answer_becomes_its_shape(app):
    out = st.site_data({"path": "/huge"}, app=app)
    assert out["outline"]["rows"]["listOf"] == 200
    found = st.site_data({"path": "/huge", "find": "xxx"}, app=app)
    assert found["matches"] == 200 and len(json.dumps(found)) < st.DATA_MAX_CHARS + 500


def _archive(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"repo-main/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_source_is_fetched_filtered_cached_and_survives_an_outage(monkeypatch):
    monkeypatch.setattr(st, "_source", {"files": {}, "at": None})
    content = _archive({"frontend/lib/rideBadges.ts": "frontsvin: '🐗'", "frontend/components/admin/X.tsx": "x",
                        "backend/services/division_agent/chat.py": "x", "backend/data/riders.json": "{}",
                        "ZP rider example.ipynb": "{}"})
    calls = []

    def http(status):
        return SimpleNamespace(get=lambda url, timeout: calls.append(url) or SimpleNamespace(
            status_code=status, content=content))

    assert list(st.site_source(http=http(200), clock=lambda: 0.0)) == ["frontend/lib/rideBadges.ts"]
    st.site_source(http=http(200), clock=lambda: 10.0)
    assert len(calls) == 1
    later = st.SOURCE_TTL_SECONDS + 1.0
    assert st.site_source(http=http(500), clock=lambda: later)  # the last good copy
    st.site_source(http=http(500), clock=lambda: later + 1)
    assert len(calls) == 2  # no retry storm


def test_search_and_read():
    files = {"a.ts": "one\nspurttrøje og bjergtrøje\n", "b.ts": "spurttrøje\n" * 50, "c.ts": "badge '🐗'"}
    out = st.search_site("Spurttrøje bjergtrøje", files=files)
    assert [f["path"] for f in out["files"]] == ["a.ts", "b.ts"]
    assert out["files"][0]["lines"] == ["2: spurttrøje og bjergtrøje"]
    assert st.search_site("hvad er 🐗", files=files)["files"][0]["path"] == "c.ts"
    assert st.read_site_file("a.ts", 2, files=files)["text"] == "spurttrøje og bjergtrøje"
    assert "error" in st.read_site_file("../../etc/passwd", files=files)
    assert "error" in st.search_site("", files=files)


def _converse(claude, **kwargs):
    return chat.converse([{"role": "user", "content": "?"}], model="m", client=claude, answer_after=70,
                         tools={"search_site": lambda _a: {"files": []}}, **kwargs)


def test_the_last_turn_must_answer_without_tools():
    claude = FakeClaude([_tool("search_site"), _tool("search_site"), _reply("Svar")])
    text, _ = _converse(claude, max_turns=3)
    assert text == "Svar"
    assert [c.get("tool_choice") for c in claude.calls] == [None, None, {"type": "none"}]


def test_a_slow_lookup_is_cut_short_and_no_answer_goes_to_the_admins():
    times = iter([0.0, 71.0])
    claude = FakeClaude([_tool("search_site"), _reply(chat.NO_ANSWER)])
    text, usage = _converse(claude, max_turns=12, clock=lambda: next(times))
    assert text == "" and usage["stopReason"] == "no_answer_in_time"
