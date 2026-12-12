"""Admin: rider notices and race restrictions.

Notices are messages shown to logged-in riders (one rider or all riders).
A race restriction holds a rider's signups off Zwift until it is lifted.
Registered on admin_bp (defined in routes/admin.py).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from flask import jsonify, request

from authz import AuthzError, require_admin
from extensions import db
from routes.admin import admin_bp
from services.notices import (
    NoticeError,
    create_notice,
    delete_notice,
    dismissal_counts,
    list_notices,
    update_notice,
)
from services.race_signups import (
    OPEN_SIGNUP_STATUSES,
    SIGNUP_HELD,
    hold_rider_signups,
    is_race_past,
    release_rider_signups,
)

logger = logging.getLogger(__name__)


def _admin_or_error():
    try:
        return require_admin(request), None
    except AuthzError as e:
        return None, (jsonify({"error": e.message}), e.status_code)


def _admin_uid(decoded: dict) -> str:
    return str(decoded.get("uid") or "")


@admin_bp.route("/admin/notices", methods=["GET"])
def admin_list_notices():
    _decoded, err = _admin_or_error()
    if err:
        return err
    try:
        zwift_id = (request.args.get("zwiftId") or "").strip() or None
        notices = list_notices(db, zwift_id)
        closable = [n["id"] for n in notices if n["kind"] == "closable"]
        counts = dismissal_counts(db, closable) if closable else {}
        for n in notices:
            n["dismissedCount"] = counts.get(n["id"], 0)
        return jsonify({"notices": notices}), 200
    except Exception as e:
        logger.exception("List notices failed")
        return jsonify({"error": str(e)}), 500


@admin_bp.route("/admin/notices", methods=["POST"])
def admin_create_notice():
    decoded, err = _admin_or_error()
    if err:
        return err
    try:
        notice = create_notice(db, request.get_json(silent=True) or {}, _admin_uid(decoded))
        return jsonify({"notice": notice}), 201
    except NoticeError as e:
        return jsonify({"error": e.message}), e.status_code
    except Exception as e:
        logger.exception("Create notice failed")
        return jsonify({"error": str(e)}), 500


@admin_bp.route("/admin/notices/<notice_id>", methods=["PATCH"])
def admin_update_notice(notice_id: str):
    decoded, err = _admin_or_error()
    if err:
        return err
    try:
        notice = update_notice(db, notice_id, request.get_json(silent=True) or {}, _admin_uid(decoded))
        return jsonify({"notice": notice}), 200
    except NoticeError as e:
        return jsonify({"error": e.message}), e.status_code
    except Exception as e:
        logger.exception("Update notice failed")
        return jsonify({"error": str(e)}), 500


@admin_bp.route("/admin/notices/<notice_id>", methods=["DELETE"])
def admin_delete_notice(notice_id: str):
    _decoded, err = _admin_or_error()
    if err:
        return err
    try:
        delete_notice(db, notice_id)
        return jsonify({"ok": True}), 200
    except NoticeError as e:
        return jsonify({"error": e.message}), e.status_code
    except Exception as e:
        logger.exception("Delete notice failed")
        return jsonify({"error": str(e)}), 500


def _restriction_payload(data: dict) -> dict:
    r = data.get("raceRestriction") if isinstance(data.get("raceRestriction"), dict) else {}
    return {
        "active": r.get("active") is True,
        "reason": str(r.get("reason") or ""),
        "setAt": r.get("setAt"),
        "setBy": r.get("setBy"),
        "liftedAt": r.get("liftedAt"),
        "liftedBy": r.get("liftedBy"),
    }


def _rider_signups(zwift_id: str) -> list[dict]:
    """Signups for races that have not started, with race names, for the admin panel."""
    now = datetime.now(timezone.utc)
    rows = []
    docs = db.collection_group("signups").where("zwiftId", "==", str(zwift_id)).stream()
    for doc in docs:
        data = doc.to_dict() or {}
        status = str(data.get("status") or "")
        if status not in OPEN_SIGNUP_STATUSES and status != SIGNUP_HELD:
            continue
        race_id = str(data.get("raceId") or doc.reference.parent.parent.id)
        race_doc = db.collection("races").document(race_id).get()
        if not race_doc.exists:
            continue
        race = race_doc.to_dict() or {}
        if is_race_past(race, now):
            continue
        rows.append({
            "raceId": race_id,
            "raceName": str(race.get("name") or race_id),
            "date": race.get("date") if isinstance(race.get("date"), str) else None,
            "status": status,
            "lastError": str(data.get("lastError") or ""),
        })
    rows.sort(key=lambda r: str(r.get("date") or ""))
    return rows


def _load_user(user_id: str):
    snap = db.collection("users").document(str(user_id)).get()
    if not snap.exists:
        return None, None
    data = snap.to_dict() or {}
    return snap, data


@admin_bp.route("/admin/users/<user_id>/race-restriction", methods=["GET"])
def admin_get_race_restriction(user_id: str):
    _decoded, err = _admin_or_error()
    if err:
        return err
    try:
        snap, data = _load_user(user_id)
        if snap is None:
            return jsonify({"error": "User not found"}), 404
        zwift_id = str(data.get("zwiftId") or user_id)
        return jsonify({
            "restriction": _restriction_payload(data),
            "signups": _rider_signups(zwift_id),
        }), 200
    except Exception as e:
        logger.exception("Get race restriction failed for %s", user_id)
        return jsonify({"error": str(e)}), 500


@admin_bp.route("/admin/users/<user_id>/race-restriction", methods=["POST"])
def admin_set_race_restriction(user_id: str):
    decoded, err = _admin_or_error()
    if err:
        return err
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("active"), bool):
        return jsonify({"error": "active must be true or false"}), 400
    active = body["active"]
    reason = str(body.get("reason") or "").strip()[:500]
    try:
        snap, data = _load_user(user_id)
        if snap is None:
            return jsonify({"error": "User not found"}), 404
        zwift_id = str(data.get("zwiftId") or user_id)
        now = datetime.now(timezone.utc).isoformat()
        current = data.get("raceRestriction") if isinstance(data.get("raceRestriction"), dict) else {}
        if active:
            restriction = {
                **current,
                "active": True,
                "reason": reason or str(current.get("reason") or ""),
                "setAt": current.get("setAt") if current.get("active") is True else now,
                "setBy": current.get("setBy") if current.get("active") is True else _admin_uid(decoded),
                "liftedAt": None,
                "liftedBy": None,
            }
        else:
            restriction = {
                **current,
                "active": False,
                "liftedAt": now,
                "liftedBy": _admin_uid(decoded),
            }
        # Write the flag first: signups made during the hold/release see it.
        db.collection("users").document(str(user_id)).set({"raceRestriction": restriction}, merge=True)
        summary = hold_rider_signups(zwift_id) if active else release_rider_signups(zwift_id)
        return jsonify({
            "restriction": _restriction_payload({"raceRestriction": restriction}),
            "summary": summary,
            "signups": _rider_signups(zwift_id),
        }), 200
    except Exception as e:
        logger.exception("Set race restriction failed for %s", user_id)
        return jsonify({"error": str(e)}), 500
