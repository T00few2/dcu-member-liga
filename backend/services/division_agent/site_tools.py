"""General read access for the Discord help bot, so it can answer what no hand-made tool covers.

Two sources, both of which follow the site by themselves:

- `site_data`: the app's own GET endpoints, called in-process as an anonymous visitor. The
  endpoints are read from the running app, so a new one is available at once, and the app's
  own access rules decide what is public: the bot sees nothing a logged-out visitor cannot.
- `search_site` / `read_site_file`: the source code of the live site (the public GitHub repo's
  main branch, which is what gets deployed). It holds every rule, label, icon and text.

Nothing here writes, sends credentials or takes a URL from the model.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import tarfile
import time
from typing import Any, Callable

import requests
from flask import current_app

logger = logging.getLogger(__name__)

# --- public data -------------------------------------------------------------------------

DATA_MAX_CHARS = 12000
MAX_RECORDS = 25
# GET routes that are not public league data: admin, machine-to-machine, login flows, files.
_PRIVATE_ROUTE = re.compile(r"^/(admin|bot|club-api|campaign-content|discord|strava|zwift|static)(/|$)")
# Internal fields some public documents carry: settings of the agent, and unproven suspicions.
_PRIVATE_FIELD = re.compile(r"secret|token|password|email|^flagged|^predictor|^divisionAgent$", re.I)
_OWN_IDENTITY = {"zwiftId", "name", "userId"}  # dropped from `mine`: Claude never gets the rider's identity


def endpoints(app: Any) -> list[str]:
    """The app's public GET endpoints, with the first line of their docstring."""
    out = []
    for rule in app.url_map.iter_rules():
        if "GET" not in (rule.methods or ()) or _PRIVATE_ROUTE.match(rule.rule):
            continue
        doc = (getattr(app.view_functions.get(rule.endpoint), "__doc__", None) or "").strip().splitlines()
        out.append(rule.rule + (f" - {doc[0].strip()}" if doc else ""))
    return sorted(set(out))


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if not _PRIVATE_FIELD.search(str(k))}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _outline(value: Any, depth: int = 4) -> Any:
    """The shape of a large value: keys, list lengths and the first item."""
    if isinstance(value, dict):
        if depth == 0:
            return "{…}"
        out = {k: _outline(v, depth - 1) for k, v in list(value.items())[:40]}
        if len(value) > 40:
            out["…"] = f"{len(value) - 40} more keys"
        return out
    if isinstance(value, list):
        if not value:
            return []
        return {"listOf": len(value), "first": _outline(value[0], depth - 1) if depth else "…"}
    return value[:80] if isinstance(value, str) else value


def _size(value: Any) -> int:
    return len(json.dumps(value, default=str, ensure_ascii=False))


def _select(value: Any, steps: list[str]) -> Any:
    """Follow `a/b/*/c`. A step on a list is an index, `*` or `field=text`; the last step may
    name several fields (`id,name`)."""
    if not steps:
        return value
    step, rest = steps[0], steps[1:]
    if step == "*":
        if isinstance(value, dict):
            return {k: _select(v, rest) for k, v in value.items()}
        return [_select(v, rest) for v in value] if isinstance(value, list) else None
    if isinstance(value, list):
        if step.isdigit():
            return _select(value[int(step)], rest) if int(step) < len(value) else None
        if "=" in step:
            field, _, text = step.partition("=")
            wanted = text.strip().lower()
            return [_select(v, rest) for v in value if isinstance(v, dict)
                    and wanted in str(v.get(field.strip(), "")).lower()]
        return [_select(v, steps) for v in value]
    if isinstance(value, dict):
        keys = {str(k).lower(): k for k in value}
        if step.lower() in keys:
            return _select(value[keys[step.lower()]], rest)
        if "," in step and not rest:
            return {keys[f]: value[keys[f]] for f in (s.strip().lower() for s in step.split(",")) if f in keys}
    return None


def _records(value: Any, match: Callable[[dict], bool], path: str = "") -> list[dict]:
    """The objects that match, with where they were found. Looks inside a match for nothing more."""
    if isinstance(value, dict):
        if match(value):
            return [{"at": path or "/", "record": value}]
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)  # type: ignore[assignment]
    else:
        return []
    out: list[dict] = []
    for key, child in items:
        out.extend(_records(child, match, f"{path}/{key}"))
    return out


def _has_text(wanted: str) -> Callable[[dict], bool]:
    return lambda rec: any(isinstance(v, str) and wanted in v.lower() for v in rec.values())


def site_data(args: dict, *, zwift_id: str | None = None, app: Any = None) -> dict:
    """Read one public endpoint. `select` narrows the answer, `find` keeps the objects that
    contain a text, `mine` the objects about the asking (linked) rider."""
    try:
        app = app or current_app._get_current_object()
    except RuntimeError:
        return {"error": "The site's data is not available right now."}
    path = "/" + str(args.get("path") or "").strip().lstrip("/")
    if path == "/":
        return {"endpoints": endpoints(app)}
    if _PRIVATE_ROUTE.match(path.split("?")[0]) or not re.fullmatch(r"/[\w\-/.~?=&,:+]*", path) or ".." in path:
        return {"error": "Not a public endpoint.", "endpoints": endpoints(app)}
    response = app.test_client().get(path)  # no credentials: exactly what a logged-out visitor gets
    if response.status_code in (401, 403):
        return {"error": "Only visible to logged-in users, so you cannot read it."}
    data = response.get_json(silent=True)
    if response.status_code != 200 or data is None:
        return {"error": f"No data (status {response.status_code}).", "endpoints": endpoints(app)}
    data = _clean(data)
    steps = [s for s in str(args.get("select") or "").split("/") if s.strip()]
    if steps:
        data = _select(data, steps)
    find = str(args.get("find") or "").strip().lower()
    if args.get("mine"):
        if not zwift_id:
            return {"error": "The rider has not linked Discord, so their own rows cannot be found."}
        data = [{"at": r["at"], "record": {k: v for k, v in r["record"].items() if k not in _OWN_IDENTITY}}
                for r in _records(data, lambda rec: str(rec.get("zwiftId") or "") == str(zwift_id))]
    elif find:
        data = _records(data, _has_text(find))
    if args.get("mine") or find:
        total = len(data)
        shown = data[:MAX_RECORDS]
        while len(shown) > 1 and _size(shown) > DATA_MAX_CHARS:
            shown = shown[:len(shown) // 2]
        if _size(shown) > DATA_MAX_CHARS:
            shown = [{"at": r["at"], "outline": _outline(r["record"])} for r in shown]
        return {"matches": total, "records": shown}
    if _size(data) > DATA_MAX_CHARS:
        return {"tooLarge": "Only the shape is shown. Narrow it with select, find or mine.",
                "outline": _fit_outline(data)}
    return {"data": data}


def _fit_outline(data: Any) -> Any:
    for depth in (6, 5, 4, 3, 2):
        out = _outline(data, depth)
        if _size(out) <= DATA_MAX_CHARS:
            return out
    return _outline(data, 1)


# --- the site's source -------------------------------------------------------------------

SOURCE_REPO = os.getenv("SITE_SOURCE_REPO", "T00few2/dcu-member-liga")
SOURCE_URL = f"https://codeload.github.com/{SOURCE_REPO}/tar.gz/refs/heads/main"
SOURCE_TTL_SECONDS = 3600
SOURCE_RETRY_SECONDS = 300
_SOURCE_DIRS = ("frontend/app/", "frontend/components/", "frontend/lib/", "backend/routes/", "backend/services/")
_SOURCE_TYPES = (".ts", ".tsx", ".py")
# Not about what riders see, or about how checks are tuned: the admin pages, the agent itself, placement
# predictions (their answers need an admin), and login.
_SOURCE_SKIP = re.compile(r"admin|division_agent|bot_routes|predictor|sticky|auth|seed", re.I)
SEARCH_FILES = 8
SEARCH_LINES = 6
READ_LINES = 160
READ_CHARS = 14000

_source: dict[str, Any] = {"files": {}, "at": None}


def _unpack(archive: bytes) -> dict[str, str]:
    files = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar:
            path = member.name.partition("/")[2]  # drop the archive's top folder
            if (not member.isfile() or not path.startswith(_SOURCE_DIRS) or not path.endswith(_SOURCE_TYPES)
                    or _SOURCE_SKIP.search(path)):
                continue
            handle = tar.extractfile(member)
            if handle:
                files[path] = handle.read().decode("utf-8", "replace")
    return files


def site_source(*, http: Any = requests, clock: Callable[[], float] = time.monotonic) -> dict[str, str]:
    """path -> text of the live site's source. Cached; on failure the last good copy is reused."""
    now = clock()
    if _source["at"] is not None and now < _source["at"]:
        return _source["files"]
    try:
        res = http.get(SOURCE_URL, timeout=20)
        if res.status_code != 200:
            raise ValueError(f"status {res.status_code}")
        files = _unpack(res.content)
        if not files:
            raise ValueError("no source files")
        _source.update(files=files, at=now + SOURCE_TTL_SECONDS)
    except Exception as exc:
        logger.warning("site source: could not fetch %s: %s", SOURCE_URL, exc)
        _source["at"] = now + SOURCE_RETRY_SECONDS
    return _source["files"]


_UNAVAILABLE = {"error": "The site's source is not available right now."}


def search_site(query: str, *, files: dict[str, str] | None = None) -> dict:
    """Files that contain the words of the query, those with most different words first."""
    files = site_source() if files is None else files
    if not files:
        return dict(_UNAVAILABLE)
    # Emojis count as words: riders ask what an icon means.
    words = {w.lower() for w in re.findall(r"\w{3,}|[^\w\s\x00-ɏ -⁯]", query or "")}
    if not words:
        return {"error": "Give one or more words of at least three letters."}
    hits = []
    for path, text in files.items():
        low = text.lower()
        found = {w for w in words if w in low}
        if not found:
            continue
        lines = []
        for number, line in enumerate(text.splitlines(), 1):
            n = sum(w in line.lower() for w in found)
            if n:
                lines.append((-n, number, line.strip()[:240]))
        lines.sort()
        best = -lines[0][0] if lines else 0
        hits.append(((len(found), best, len(lines)), path, sorted(lines[:SEARCH_LINES], key=lambda x: x[1])))
    hits.sort(key=lambda h: h[0], reverse=True)
    return {"files": [{"path": path, "lines": [f"{n}: {line}" for _, n, line in lines]}
                      for _, path, lines in hits[:SEARCH_FILES]],
            "filesMatched": len(hits)}


def read_site_file(path: str, line: int = 1, *, files: dict[str, str] | None = None) -> dict:
    files = site_source() if files is None else files
    if not files:
        return dict(_UNAVAILABLE)
    text = files.get(str(path or "").strip().lstrip("/"))
    if text is None:
        return {"error": "No such file. Use a path from search_site."}
    lines = text.splitlines()
    start = max(1, min(int(line or 1), max(1, len(lines))))
    chunk = "\n".join(lines[start - 1:start - 1 + READ_LINES])[:READ_CHARS]
    return {"path": path, "fromLine": start, "totalLines": len(lines), "text": chunk}


SPECS = [
    {
        "name": "site_data",
        "description": "Any public data of the league's site: races with their settings, point segments (FAL: "
                       "sprints and climbs) and full results, full standings with the points each race gave, "
                       "jerseys, events (tours, classics, cups), league settings, clubs, trainers, earlier "
                       "seasons, live races and more. Call with no path to list the endpoints. Answers can be "
                       "huge: start with `select`, `find` or `mine`; a too large answer returns only its shape.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Endpoint, e.g. /races or /league/standings."},
                "select": {"type": "string",
                           "description": "Path into the answer, steps separated by /. On a list: an index, * or "
                                          "field=text. The last step may list fields. E.g. "
                                          "races/*/id,name,date or races/name=Stage 2/raceGroups"},
                "find": {"type": "string", "description": "Only the objects that contain this text."},
                "mine": {"type": "boolean",
                         "description": "Only the asking rider's own rows (they must have linked Discord)."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "search_site",
        "description": "Search the source code of the league's live site, which holds every rule, calculation, "
                       "page text, label, badge and icon. Page texts are Danish, code is English: give a few "
                       "words of both, including synonyms (e.g. \"spurttrøje bjergtrøje jersey sprint kom\"), "
                       "or an emoji.",
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}},
                         "required": ["query"], "additionalProperties": False},
    },
    {
        "name": "read_site_file",
        "description": f"Read {READ_LINES} lines of a file found with search_site, from the given line.",
        "input_schema": {"type": "object",
                         "properties": {"path": {"type": "string"}, "line": {"type": "integer"}},
                         "required": ["path"], "additionalProperties": False},
    },
]


def tool_set(zwift_id: str | None) -> dict[str, Callable[[dict], dict]]:
    return {
        "site_data": lambda a: site_data(a, zwift_id=zwift_id),
        "search_site": lambda a: search_site(str(a.get("query") or "")),
        "read_site_file": lambda a: read_site_file(str(a.get("path") or ""), a.get("line") or 1),
    }
