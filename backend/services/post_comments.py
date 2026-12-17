"""Reporting and deleting comments on news posts (posts/{postId}/comments/{commentId})."""

from __future__ import annotations

from firebase_admin import firestore


class CommentError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def delete_comment(db, post_id: str, comment_id: str, uid: str, is_admin: bool) -> None:
    """Delete a comment and lower the post's commentCount. Only the author or an admin may."""
    post_ref = db.collection("posts").document(post_id)
    comment_ref = post_ref.collection("comments").document(comment_id)

    @firestore.transactional
    def txn(transaction):
        post_snap = post_ref.get(transaction=transaction)
        comment_snap = comment_ref.get(transaction=transaction)
        if not comment_snap.exists:
            raise CommentError("Comment not found", 404)
        if not is_admin and (comment_snap.to_dict() or {}).get("uid") != uid:
            raise CommentError("You can only delete your own comments", 403)
        transaction.delete(comment_ref)
        if post_snap.exists:
            count = (post_snap.to_dict() or {}).get("commentCount") or 0
            transaction.update(post_ref, {"commentCount": max(0, count - 1)})

    txn(db.transaction())


def report_comment(db, post_id: str, comment_id: str) -> None:
    """Mark a comment as reported."""
    comment_ref = db.collection("posts").document(post_id).collection("comments").document(comment_id)
    if not comment_ref.get().exists:
        raise CommentError("Comment not found", 404)
    comment_ref.update({"reported": True})
