from __future__ import annotations

import logging
import time

from flask import jsonify, request

from authz import AuthzError, verify_user_token
from extensions import db, get_zwift_service, zr_service
from services import shared_state
from services.category_engine import serialize_liga_category
from services.liga_categories_core import _load_liga_settings, _resolve_categories
from services.participant_rows import build_participant_row
from services.user_service import UserService
from services.zwift_tokens import get_valid_access_token
from services.zwiftracing import phenotype_from_payload
from routes.users import users_bp

logger = logging.getLogger(__name__)


# Only the top-level user fields build_participant_row reads. Skipping the rest
# (verification history, connections, equipment, ...) keeps the 2000-doc read small.
PARTICIPANT_FIELDS = [
    "name",
    "zwiftId",
    "club",
    "zwiftProfile",
    # The power curve is most of a user doc; read only the parts the row uses
    # (not cpBestEfforts.pointsWattsPerKg, which is as large as pointsWatts).
    "zwiftPowerCurve.relevantCpEfforts",
    "zwiftPowerCurve.activityCountInRange",
    "zwiftPowerCurve.cpBestEfforts.pointsWatts",
    "zwiftPowerCurve.cpBestEfforts.activityCountInRange",
    "zwiftRacing",
    "ligaCategory",
]

# The rows of every registered rider, built by one server and shared by all (reading them
# takes about 5 s). Changes a rider or an admin waits to see refresh them at once (see
# REFRESH_PARTICIPANTS_ENDPOINTS); background syncs show within this many seconds.
PARTICIPANTS_KEY = "participants"
PARTICIPANTS_TTL_SECONDS = 300
MAX_PARTICIPANTS = 2000

# Successful POSTs to these change rows on Deltagere, the results page or statistics.
REFRESH_PARTICIPANTS_ENDPOINTS = frozenset({
    "users.signup",
    "users.select_category",
    "admin.save_liga_categories_config",
    "admin.assign_liga_categories",
    "admin.reset_liga_category_assignments",
    "admin.reassign_liga_category",
    "admin.predict_assign_liga_category",
    "admin.manual_assign_liga_category",
    "admin.release_manual_liga_category",
    "admin.transfer_liga_category",
    "admin.undo_category_transfer",
    "admin.refresh_zr_stats",
    "admin.refresh_zwift_profile",
})


def _parse_limit(raw_limit: str | None) -> int:
    try:
        return max(1, min(int(raw_limit or 1000), 2000))
    except (ValueError, TypeError):
        return 1000


def _participant_rows(fetch_limit: int) -> list[dict]:
    """Participant rows for the first `fetch_limit` registered riders (by document id)."""
    rows = shared_state.cached(
        db, PARTICIPANTS_KEY, PARTICIPANTS_TTL_SECONDS, _build_participant_rows, keep_local=False,
    )
    return rows[:fetch_limit]


def _build_participant_rows() -> list[dict]:
    participants = []
    malformed = 0
    padded_sprints = 0
    user_objects = UserService.get_all_participants(limit=MAX_PARTICIPANTS, fields=PARTICIPANT_FIELDS)
    rank_cats = _resolve_categories(_load_liga_settings(db)) if db else None

    for user in user_objects:
        try:
            row, cp5s_estimated = build_participant_row(user, serialize_liga_category, rank_cats)
            participants.append(row)
            if cp5s_estimated:
                padded_sprints += 1
        except Exception as rider_error:
            malformed += 1
            logger.warning("Skipping malformed participant user_id=%s: %s", user.id, rider_error)

    if malformed:
        logger.warning("Participants endpoint skipped malformed users: %s", malformed)
    if padded_sprints:
        logger.info("Participants endpoint repaired padded 5s efforts: %s", padded_sprints)

    return participants


@users_bp.after_app_request
def _refresh_participants_after_change(response):
    """Throw the shared rows away after a change somebody waits to see."""
    if (
        request.method == "POST"
        and request.endpoint in REFRESH_PARTICIPANTS_ENDPOINTS
        and response.status_code < 400
        and db
    ):
        try:
            shared_state.forget(db, PARTICIPANTS_KEY)
        except Exception:
            # The change itself is saved: report that, and let the rows refresh by age.
            logger.exception("Could not refresh the participant rows after %s", request.endpoint)
    return response


@users_bp.route("/participants", methods=["GET"])
def get_participants():
    try:
        verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    if not db:
        return jsonify({"error": "DB not available"}), 500

    try:
        rows = _participant_rows(_parse_limit(request.args.get("limit")))
        return jsonify({"participants": rows}), 200
    except Exception as e:
        logger.error("Participants List Error: %s", e)
        return jsonify({"message": str(e)}), 500


def _build_lookup() -> dict[str, dict]:
    lookup: dict[str, dict] = {}
    for row in _participant_rows(MAX_PARTICIPANTS):
        zwift_id = str(row.get("zwiftId") or "").strip()
        if not zwift_id:
            continue
        lookup[zwift_id] = {
            "club": row.get("club") or None,
            "category": row.get("category"),
            "weightInGrams": row.get("weightInGrams"),
        }
    return lookup


@users_bp.route("/participants/lookup", methods=["GET"])
def get_participant_lookup():
    """Small per-rider map (club, category, weight) for pages that only label riders."""
    try:
        verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    if not db:
        return jsonify({"error": "DB not available"}), 500

    try:
        return jsonify({"riders": _build_lookup()}), 200
    except Exception as e:
        logger.error("Participant lookup error: %s", e)
        return jsonify({"message": str(e)}), 500


_member_count_cache: dict[str, float | int | None] = {"value": None, "at": 0.0}


@users_bp.route("/public/member-count", methods=["GET"])
def get_public_member_count():
    if not db:
        return jsonify({"error": "DB not available"}), 500
    try:
        now = time.monotonic()
        cached = _member_count_cache["value"]
        cached_at = float(_member_count_cache["at"] or 0)
        if cached is not None and now - cached_at < 300:
            return jsonify({"memberCount": cached}), 200
        # Firestore counts; reading the documents would cost one read per member.
        query = db.collection("users").where("registration.status", "==", "complete")
        count = int(query.count().get()[0][0].value)
        _member_count_cache["value"] = count
        _member_count_cache["at"] = now
        return jsonify({"memberCount": count}), 200
    except Exception as e:
        logger.error("Member count error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/stats", methods=["GET"])
def get_stats():
    target_user = None
    try:
        decoded_token = verify_user_token(request)
        uid = decoded_token["uid"]
        target_user = UserService.get_user_by_auth_uid(uid)
    except AuthzError:
        pass
    except Exception as e:
        logger.error("Token lookup failed in stats: %s", e)

    zr_data = {}
    zwift_data = {}

    if target_user and db:
        try:
            zwift_id = target_user.zwift_id
            if zwift_id:
                try:
                    zr_json = zr_service.get_rider_data(str(zwift_id))
                    if zr_json:
                        data = zr_json if "race" in zr_json else (zr_json.get("data") or {})
                        race = data.get("race") or {}
                        zr_data = {
                            "currentRating": (race.get("current") or {}).get("rating", "N/A"),
                            "max30Rating": (race.get("max30") or {}).get("rating", "N/A"),
                            "max90Rating": (race.get("max90") or {}).get("rating", "N/A"),
                            "phenotype": phenotype_from_payload(data),
                            "finishes": race.get("finishes", 0),
                            "wins": race.get("wins", 0),
                            "podiums": race.get("podiums", 0),
                            "dnfs": race.get("dnfs", 0),
                        }
                except Exception as zr_e:
                    logger.error("ZwiftRacing fetch error: %s", zr_e)

                try:
                    zwift_service = get_zwift_service()
                    access_token = get_valid_access_token(str(target_user.id), zwift_service)
                    profile = zwift_service.get_profile(user_access_token=access_token) if access_token else None
                    if profile:
                        competition = profile.get("competitionMetrics") or {}
                        weight_raw = profile.get("weight")
                        if weight_raw is None:
                            weight_raw = competition.get("weightInGrams")
                        try:
                            weight_kg = float(weight_raw) / 1000 if weight_raw is not None else None
                        except (TypeError, ValueError):
                            weight_kg = None
                        zwift_data = {
                            "ftp": competition.get("ftp", "N/A"),
                            "weight": f"{weight_kg} kg"
                            if weight_kg is not None
                            else "N/A",
                            "height": f"{round(profile.get('heightInMillimeters', 0) / 10, 0)} cm"
                            if profile.get("heightInMillimeters")
                            else "N/A",
                            "racingScore": competition.get("racingScore", "N/A"),
                            "zftp": competition.get("zftp", "N/A"),
                            "zmap": competition.get("zmap", "N/A"),
                            "vo2max": competition.get("vo2max", "N/A"),
                        }
                except Exception as z_e:
                    logger.error("Zwift API fetch error: %s", z_e)

        except Exception as e:
            logger.error("Error fetching stats: %s", e)

    stats_data = {
        "stats": [
            {"platform": "Zwift", **zwift_data},
            {"platform": "ZwiftRacing", **zr_data},
        ]
    }
    return jsonify(stats_data), 200

