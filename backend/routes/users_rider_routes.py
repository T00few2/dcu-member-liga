"""One rider's public profile: ratings and results from this and earlier seasons."""
from __future__ import annotations

import logging

from flask import jsonify, request

from authz import AuthzError, verify_user_token
from extensions import db
from routes.users import users_bp
from routes.users_stats_routes import MAX_PARTICIPANTS, _participant_rows
from services import predictor_snapshots, shared_state
from services.results.rider_history import (
    list_archived_seasons,
    load_archived_season,
    load_current_season,
    rider_season,
)

logger = logging.getLogger(__name__)

# One shared copy per season, so none of them grows as seasons are added.
RESULTS_KEY = "rider-results"
CURRENT_TTL_SECONDS = 120
# Archives do not change, but one can be read while it is still being copied.
ARCHIVED_TTL_SECONDS = 3600
# Snapshots are taken once a day at most.
MONTH_AGO_KEY = "scores-month-ago"
MONTH_AGO_TTL_SECONDS = 3600


def _seasons():
    """(id, name, results by rider) for this season (no id), then the archived ones, newest first."""
    yield None, None, shared_state.cached(
        db, RESULTS_KEY, CURRENT_TTL_SECONDS, lambda: load_current_season(db),
    )
    for archive_id, name in list_archived_seasons(db):
        yield archive_id, name, shared_state.cached(
            db, f"{RESULTS_KEY}:{archive_id}", ARCHIVED_TTL_SECONDS,
            lambda archive_id=archive_id: load_archived_season(db, archive_id),
        )


def _scores_month_ago(zwift_id: str) -> dict:
    return shared_state.cached(
        db, MONTH_AGO_KEY, MONTH_AGO_TTL_SECONDS, lambda: predictor_snapshots.scores_month_ago(db),
    ).get(zwift_id) or {}


def _image_src(zwift_id: str) -> str | None:
    """The rider's Zwift picture. Not in the participant rows: only the profile page shows it."""
    docs = db.collection("users").where("zwiftId", "==", zwift_id).select(["zwiftProfile.imageSrc"]).limit(1).stream()
    for doc in docs:
        return ((doc.to_dict() or {}).get("zwiftProfile") or {}).get("imageSrc")
    return None


@users_bp.route("/riders/<zwift_id>", methods=["GET"])
def get_rider(zwift_id: str):
    try:
        verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    if not db:
        return jsonify({"error": "DB not available"}), 500

    try:
        participant = next(
            (row for row in _participant_rows(MAX_PARTICIPANTS) if str(row.get("zwiftId") or "") == zwift_id), None,
        )
        category = ((participant or {}).get("ligaCategory") or {}).get("category")
        found = []
        seasons = []
        for season_id, name, riders in _seasons():
            rider = riders.get(zwift_id)
            if rider:
                found.append(rider)
                # The division they race in now says nothing about earlier seasons.
                own = category if season_id is None else None
                seasons.append({"id": season_id, "name": name, **rider_season(rider, own)})

        if not participant and not found:
            return jsonify({"message": "Rider not found"}), 404

        def latest(field: str) -> str | None:
            return next((s[field] for s in [participant or {}, *found] if s.get(field)), None)

        return jsonify({
            "zwiftId": zwift_id,
            "name": latest("name") or zwift_id,
            "club": latest("club"),
            "imageSrc": _image_src(zwift_id) if participant else None,
            "participant": participant,
            "scoresMonthAgo": _scores_month_ago(zwift_id) if participant else {},
            "seasons": seasons,
        }), 200
    except Exception as e:
        logger.error("Rider profile error: %s", e)
        return jsonify({"message": str(e)}), 500
