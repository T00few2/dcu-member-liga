"""Reporting and deleting comments through the backend."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from authz import AuthzError
from routes import posts
from services import post_comments


class Ref:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def collection(self, name):
        return SimpleNamespace(document=lambda doc_id: Ref(self.store, f"{self.path}/{name}/{doc_id}"))

    def get(self, transaction=None):
        data = self.store.get(self.path)
        return SimpleNamespace(exists=data is not None, to_dict=lambda: data)

    def update(self, data):
        self.store[self.path].update(data)


@pytest.fixture
def call(monkeypatch):
    store = {
        "posts/p": {"status": "published", "commentCount": 2},
        "posts/p/comments/mine": {"uid": "rider", "reported": False},
        "posts/p/comments/other": {"uid": "someone", "reported": False},
    }
    txn = SimpleNamespace(delete=lambda ref: store.pop(ref.path), update=lambda ref, data: ref.update(data))
    db = SimpleNamespace(
        collection=lambda name: SimpleNamespace(document=lambda doc_id: Ref(store, f"{name}/{doc_id}")),
        transaction=lambda: txn)
    monkeypatch.setattr(posts, "db", db)
    monkeypatch.setattr(post_comments, "firestore", SimpleNamespace(transactional=lambda fn: fn))
    app = Flask(__name__)
    app.register_blueprint(posts.posts_bp)

    def send(method, path, token):
        def verify(_request):
            if token is None:
                raise AuthzError("Unauthorized", 401)
            return token

        monkeypatch.setattr(posts, "verify_user_token", verify)
        return app.test_client().open(f"/posts/p/comments/{path}", method=method).status_code

    return SimpleNamespace(send=send, store=store)


RIDER = {"uid": "rider"}
ADMIN = {"uid": "boss", "admin": True}


def test_rider_deletes_own_comment_once(call):
    assert call.send("DELETE", "mine", RIDER) == 204
    assert "posts/p/comments/mine" not in call.store
    assert call.store["posts/p"]["commentCount"] == 1
    assert call.send("DELETE", "mine", RIDER) == 404
    assert call.store["posts/p"]["commentCount"] == 1


@pytest.mark.parametrize("token,status", [(RIDER, 403), ({"uid": "rider", "admin": "true"}, 403), (None, 401), (ADMIN, 204)])
def test_only_an_admin_deletes_someone_elses_comment(call, token, status):
    assert call.send("DELETE", "other", token) == status
    assert ("posts/p/comments/other" in call.store) == (status != 204)


def test_signed_in_rider_reports_a_comment(call):
    assert call.send("POST", "other/report", None) == 401
    assert call.store["posts/p/comments/other"]["reported"] is False
    assert call.send("POST", "other/report", RIDER) == 204
    assert call.store["posts/p/comments/other"] == {"uid": "someone", "reported": True}
    assert call.send("POST", "gone/report", RIDER) == 404
