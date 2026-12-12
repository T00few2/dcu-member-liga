"""Gzip for JSON API responses.

Run with:
  pytest backend/tests/test_http_compression.py -v
"""
from __future__ import annotations

import gzip
import json
import os
import sys

from flask import Flask, Response, jsonify

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from utils.http_compression import _accepts_gzip, gzip_json_response  # noqa: E402

app = Flask(__name__)
BIG = {"rows": [{"name": f"Rider {i}", "club": "Danish Zwift Racers"} for i in range(200)]}


def test_big_json_is_gzipped_when_accepted():
    with app.test_request_context():
        response = gzip_json_response(jsonify(BIG), "gzip, deflate, br")
    assert response.headers["Content-Encoding"] == "gzip"
    assert "Accept-Encoding" in response.headers["Vary"]
    assert json.loads(gzip.decompress(response.get_data())) == BIG


def test_left_alone_when_not_accepted_small_or_not_json():
    with app.test_request_context():
        assert "Content-Encoding" not in gzip_json_response(jsonify(BIG), "").headers
        assert "Content-Encoding" not in gzip_json_response(jsonify({"ok": True}), "gzip").headers
        html = Response("x" * 5000, mimetype="text/html")
        assert "Content-Encoding" not in gzip_json_response(html, "gzip").headers


def test_streamed_responses_are_not_buffered():
    with app.test_request_context():
        streamed = Response((chunk for chunk in ["{}"] * 2000), mimetype="application/json")
        assert "Content-Encoding" not in gzip_json_response(streamed, "gzip").headers


def test_accept_encoding_parsing():
    assert _accepts_gzip("gzip")
    assert _accepts_gzip("br;q=1.0, gzip;q=0.8")
    assert _accepts_gzip("*")
    assert not _accepts_gzip("gzip;q=0")
    assert not _accepts_gzip("deflate, br")
