"""Emoji reactions on news posts.

A signed-in user may add any of a fixed set of reactions to a published post, and take each back
by choosing it again. Who reacted with what is kept at posts/{postId}/reactions/{uid}; the post
itself carries reactionCounts so the page can show totals without reading every reaction.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Tuple

from firebase_admin import firestore

# Keys stored in Firestore. The frontend maps each key to its emoji (lib/postReactions.ts).
REACTION_KEYS: Tuple[str, ...] = ("like", "love", "fire", "clap", "laugh", "wow")


class ReactionError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def clean_reactions(values: Iterable) -> List[str]:
    """Known keys only, each once, in REACTION_KEYS order."""
    wanted = {v for v in (values or []) if isinstance(v, str)}
    return [key for key in REACTION_KEYS if key in wanted]


def clean_counts(counts) -> Dict[str, int]:
    """Known keys with a positive count."""
    out: Dict[str, int] = {}
    if not isinstance(counts, dict):
        return out
    for key in REACTION_KEYS:
        try:
            n = int(counts.get(key) or 0)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            out[key] = n
    return out


def toggle(mine: Iterable[str], counts, key: str) -> Tuple[List[str], Dict[str, int]]:
    """Add key to the user's reactions, or take it back when it is already there."""
    if key not in REACTION_KEYS:
        raise ReactionError("Unknown reaction", 400)
    current = clean_reactions(mine)
    totals = clean_counts(counts)
    if key in current:
        current.remove(key)
        totals[key] = max(0, totals.get(key, 0) - 1)
    else:
        current.append(key)
        totals[key] = totals.get(key, 0) + 1
    return clean_reactions(current), clean_counts(totals)


def toggle_reaction(db, post_id: str, uid: str, key: str) -> Tuple[List[str], Dict[str, int]]:
    """Toggle one reaction in a transaction. Returns the user's reactions and the post's new totals."""
    if key not in REACTION_KEYS:
        raise ReactionError("Unknown reaction", 400)

    post_ref = db.collection("posts").document(post_id)
    reaction_ref = post_ref.collection("reactions").document(uid)

    @firestore.transactional
    def txn(transaction):
        post_snap = post_ref.get(transaction=transaction)
        if not post_snap.exists:
            raise ReactionError("Post not found", 404)
        post = post_snap.to_dict() or {}
        if post.get("status") != "published":
            raise ReactionError("Post not found", 404)

        reaction_snap = reaction_ref.get(transaction=transaction)
        mine = (reaction_snap.to_dict() or {}).get("reactions", []) if reaction_snap.exists else []

        new_mine, new_counts = toggle(mine, post.get("reactionCounts"), key)

        if new_mine:
            transaction.set(reaction_ref, {
                "uid": uid,
                "reactions": new_mine,
                "updatedAt": firestore.SERVER_TIMESTAMP,
            })
        else:
            transaction.delete(reaction_ref)
        transaction.update(post_ref, {"reactionCounts": new_counts})
        return new_mine, new_counts

    return txn(db.transaction())
