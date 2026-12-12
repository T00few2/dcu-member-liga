"""Admin-written notices shown to riders when they are logged in.

A notice goes to one rider (audience "user") or every rider (audience "all").
"permanent" notices stay until an admin removes them; "closable" ones can be
closed by the rider, recorded in users/{zwiftId}.dismissedNotices.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

NOTICES_COLLECTION = "notices"
SEVERITIES = ("info", "warning", "danger")
KINDS = ("permanent", "closable")
AUDIENCES = ("user", "all")
_TITLE_MAX = 120
_MESSAGE_MAX = 2000
_LINK_LABEL_MAX = 60


class NoticeError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _clean_str(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _clean_link(value: Any) -> str:
    link = str(value or "").strip()
    if not link:
        return ""
    if link.startswith("/") and not link.startswith("//"):
        return link[:500]
    if link.startswith("https://"):
        return link[:500]
    raise NoticeError("Link must start with / or https://")


def normalize_notice_input(body: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    """Validate admin input; with ``partial`` only fields present are returned."""
    out: dict[str, Any] = {}

    def has(key: str) -> bool:
        return not partial or key in body

    if has("title"):
        out["title"] = _clean_str(body.get("title"), _TITLE_MAX)
        if not out["title"]:
            raise NoticeError("Title is required")
    if has("message"):
        out["message"] = _clean_str(body.get("message"), _MESSAGE_MAX)
    if has("severity"):
        severity = str(body.get("severity") or "info")
        if severity not in SEVERITIES:
            raise NoticeError("Invalid severity")
        out["severity"] = severity
    if has("kind"):
        kind = str(body.get("kind") or "closable")
        if kind not in KINDS:
            raise NoticeError("Invalid kind")
        out["kind"] = kind
    if has("audience"):
        audience = str(body.get("audience") or "all")
        if audience not in AUDIENCES:
            raise NoticeError("Invalid audience")
        out["audience"] = audience
        zwift_id = str(body.get("zwiftId") or "").strip()
        if audience == "user" and not zwift_id:
            raise NoticeError("A rider notice needs a zwiftId")
        out["zwiftId"] = zwift_id if audience == "user" else ""
    if has("active"):
        out["active"] = bool(body.get("active", True))
    for key in ("startsAt", "endsAt"):
        if has(key):
            raw = body.get(key)
            if raw and _parse_iso(raw) is None:
                raise NoticeError(f"Invalid {key}")
            out[key] = _parse_iso(raw).isoformat() if raw else None
    if has("linkUrl"):
        out["linkUrl"] = _clean_link(body.get("linkUrl"))
    if has("linkLabel"):
        out["linkLabel"] = _clean_str(body.get("linkLabel"), _LINK_LABEL_MAX)
    return out


def serialize_notice(doc_id: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc_id),
        "title": str(data.get("title") or ""),
        "message": str(data.get("message") or ""),
        "severity": data.get("severity") if data.get("severity") in SEVERITIES else "info",
        # Fail closed: a missing or unknown kind must not become closable.
        "kind": data.get("kind") if data.get("kind") in KINDS else "permanent",
        "audience": data.get("audience") if data.get("audience") in AUDIENCES else "all",
        "zwiftId": str(data.get("zwiftId") or ""),
        "active": bool(data.get("active", True)),
        "startsAt": data.get("startsAt"),
        "endsAt": data.get("endsAt"),
        "linkUrl": str(data.get("linkUrl") or ""),
        "linkLabel": str(data.get("linkLabel") or ""),
        "createdAt": data.get("createdAt"),
        "createdBy": data.get("createdBy"),
        "updatedAt": data.get("updatedAt"),
    }


def _rider_view(notice: dict[str, Any]) -> dict[str, Any]:
    """Only the fields a rider's browser needs."""
    keys = ("id", "title", "message", "severity", "kind", "linkUrl", "linkLabel")
    return {k: notice[k] for k in keys}


def is_live(notice: dict[str, Any], now: datetime | None = None) -> bool:
    if not notice.get("active", True):
        return False
    now = now or datetime.now(timezone.utc)
    starts = _parse_iso(notice.get("startsAt"))
    ends = _parse_iso(notice.get("endsAt"))
    if starts and now < starts:
        return False
    if ends and now >= ends:
        return False
    return True


def _load_notice_docs(db, zwift_id: str | None) -> list[dict[str, Any]]:
    col = db.collection(NOTICES_COLLECTION)
    docs = list(col.where("audience", "==", "all").stream())
    if zwift_id:
        docs += list(col.where("zwiftId", "==", str(zwift_id)).stream())
    seen: set[str] = set()
    out = []
    for doc in docs:
        if doc.id in seen:
            continue
        seen.add(doc.id)
        out.append(serialize_notice(doc.id, doc.to_dict() or {}))
    return out


def active_notices_for(
    db,
    zwift_id: str | None,
    user_data: dict[str, Any] | None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Notices this rider should see now: live, for them or everyone, not closed by them."""
    if not db:
        return []
    dismissed = (user_data or {}).get("dismissedNotices")
    dismissed = dismissed if isinstance(dismissed, dict) else {}
    out = []
    for notice in _load_notice_docs(db, zwift_id):
        if notice["audience"] == "user" and notice["zwiftId"] != str(zwift_id or ""):
            continue
        if not is_live(notice, now):
            continue
        if notice["kind"] == "closable" and notice["id"] in dismissed:
            continue
        out.append(notice)
    severity_rank = {"danger": 0, "warning": 1, "info": 2}
    kind_rank = {"permanent": 0, "closable": 1}
    out.sort(key=lambda n: (severity_rank[n["severity"]], kind_rank[n["kind"]], str(n.get("createdAt") or "")))
    return [_rider_view(n) for n in out]


def list_notices(db, zwift_id: str | None = None) -> list[dict[str, Any]]:
    """Admin listing: every notice, or one rider's plus the global ones."""
    if zwift_id:
        notices = _load_notice_docs(db, zwift_id)
    else:
        notices = [serialize_notice(d.id, d.to_dict() or {}) for d in db.collection(NOTICES_COLLECTION).stream()]
    notices.sort(key=lambda n: str(n.get("createdAt") or ""), reverse=True)
    return notices


def dismissal_counts(db, notice_ids: list[str]) -> dict[str, int]:
    """How many riders closed each notice (one pass over users with dismissals)."""
    counts = {nid: 0 for nid in notice_ids}
    if not notice_ids:
        return counts
    for doc in db.collection("users").select(["dismissedNotices"]).stream():
        dismissed = (doc.to_dict() or {}).get("dismissedNotices")
        if not isinstance(dismissed, dict):
            continue
        for nid in dismissed:
            if nid in counts:
                counts[nid] += 1
    return counts


def create_notice(db, body: dict[str, Any], admin_uid: str) -> dict[str, Any]:
    data = normalize_notice_input(body)
    now = _iso_now()
    data.update({"createdAt": now, "createdBy": admin_uid, "updatedAt": now})
    ref = db.collection(NOTICES_COLLECTION).document()
    ref.set(data)
    return serialize_notice(ref.id, data)


def update_notice(db, notice_id: str, body: dict[str, Any], admin_uid: str) -> dict[str, Any]:
    ref = db.collection(NOTICES_COLLECTION).document(str(notice_id))
    snap = ref.get()
    if not snap.exists:
        raise NoticeError("Notice not found", 404)
    current = snap.to_dict() or {}
    changes = normalize_notice_input(body, partial=True)
    if "audience" not in changes and "zwiftId" in body:
        changes.pop("zwiftId", None)
    changes.update({"updatedAt": _iso_now(), "updatedBy": admin_uid})
    ref.set(changes, merge=True)
    return serialize_notice(ref.id, {**current, **changes})


def delete_notice(db, notice_id: str) -> None:
    ref = db.collection(NOTICES_COLLECTION).document(str(notice_id))
    if not ref.get().exists:
        raise NoticeError("Notice not found", 404)
    ref.delete()


def dismiss_notice(db, user_doc_id: str, zwift_id: str, notice_id: str) -> None:
    snap = db.collection(NOTICES_COLLECTION).document(str(notice_id)).get()
    if not snap.exists:
        raise NoticeError("Notice not found", 404)
    notice = serialize_notice(snap.id, snap.to_dict() or {})
    if notice["audience"] == "user" and notice["zwiftId"] != str(zwift_id or ""):
        raise NoticeError("Notice not found", 404)
    if notice["kind"] != "closable":
        raise NoticeError("This notice can't be closed", 400)
    # Dotted path: adds this one key and leaves the rider's other dismissals alone.
    db.collection("users").document(str(user_doc_id)).update(
        {f"dismissedNotices.{notice['id']}": _iso_now()},
    )
