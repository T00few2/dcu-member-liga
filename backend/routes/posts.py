from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request
from firebase_admin import firestore

from authz import AuthzError, verify_user_token
from extensions import db
from services.post_comments import CommentError, delete_comment, report_comment
from services.post_reactions import ReactionError, toggle_reaction
from services.user_service import UserService

logger = logging.getLogger(__name__)

posts_bp = Blueprint("posts", __name__)

MAX_COMMENT_LENGTH = 2000


@posts_bp.route("/posts/<post_id>/comments", methods=["POST", "OPTIONS"])
def create_comment(post_id: str):
    if request.method == "OPTIONS":
        return "", 204

    try:
        decoded_token = verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    if not db:
        return jsonify({"message": "Database not available"}), 500

    data = request.get_json(silent=True) or {}
    body = (data.get("body") or "").strip()
    if not body:
        return jsonify({"message": "Comment body is required"}), 400
    if len(body) > MAX_COMMENT_LENGTH:
        return jsonify({"message": f"Comment must be at most {MAX_COMMENT_LENGTH} characters"}), 400

    uid = decoded_token["uid"]
    profile = UserService.get_user_by_auth_uid(uid)
    display_name = (profile.name if profile else "").strip() or "Anonym"
    parent_id = data.get("parentId") or None

    post_ref = db.collection("posts").document(post_id)
    post_snap = post_ref.get()
    if not post_snap.exists:
        return jsonify({"message": "Post not found"}), 404

    comment_ref = post_ref.collection("comments").document()
    now = firestore.SERVER_TIMESTAMP

    batch = db.batch()
    batch.set(comment_ref, {
        "uid": uid,
        "displayName": display_name,
        "body": body,
        "parentId": parent_id,
        "reported": False,
        "createdAt": now,
    })
    batch.update(post_ref, {"commentCount": firestore.Increment(1)})
    batch.commit()

    return jsonify({"id": comment_ref.id}), 201


def _change_comment(action: str, post_id: str, change):
    """Run change(decoded_token) for a signed-in user and turn its errors into a response."""
    try:
        decoded_token = verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    if not db:
        return jsonify({"message": "Database not available"}), 500

    try:
        change(decoded_token)
    except CommentError as e:
        return jsonify({"message": e.message}), e.status_code
    except Exception:
        logger.exception("Could not %s a comment on post %s", action, post_id)
        return jsonify({"message": f"Could not {action} comment"}), 500
    return "", 204


@posts_bp.route("/posts/<post_id>/comments/<comment_id>", methods=["DELETE"])
def remove_comment(post_id: str, comment_id: str):
    """Delete your own comment, or any comment as an admin."""
    return _change_comment("delete", post_id, lambda token: delete_comment(
        db, post_id, comment_id, token["uid"], token.get("admin") is True))


@posts_bp.route("/posts/<post_id>/comments/<comment_id>/report", methods=["POST"])
def flag_comment(post_id: str, comment_id: str):
    """Report a comment to the admins."""
    return _change_comment("report", post_id, lambda _token: report_comment(db, post_id, comment_id))


@posts_bp.route("/posts/<post_id>/reactions", methods=["POST", "OPTIONS"])
def react_to_post(post_id: str):
    """Add a reaction to a published post, or take it back when the user already gave it."""
    if request.method == "OPTIONS":
        return "", 204

    try:
        decoded_token = verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    if not db:
        return jsonify({"message": "Database not available"}), 500

    data = request.get_json(silent=True) or {}
    key = data.get("reaction")
    if not isinstance(key, str) or not key:
        return jsonify({"message": "reaction is required"}), 400

    try:
        mine, counts = toggle_reaction(db, post_id, decoded_token["uid"], key)
    except ReactionError as e:
        return jsonify({"message": e.message}), e.status_code
    except Exception:
        logger.exception("Reacting to post %s failed", post_id)
        return jsonify({"message": "Could not save reaction"}), 500

    return jsonify({"myReactions": mine, "reactionCounts": counts}), 200
