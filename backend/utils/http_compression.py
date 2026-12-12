"""Gzip for JSON API responses.

Cloud Functions does not compress responses, and the hot GETs (`/races`,
`/participants`) return hundreds of KB of repetitive JSON, which gzips 5-10x.
"""
from __future__ import annotations

import gzip

from flask import Response

# Below this, gzip overhead outweighs the saving.
MIN_COMPRESS_BYTES = 1024


def _accepts_gzip(accept_encoding: str) -> bool:
    """True when Accept-Encoding allows gzip (explicitly or via `*`) with a non-zero q."""
    for part in (accept_encoding or "").lower().split(","):
        token, *params = [p.strip() for p in part.split(";")]
        if token not in ("gzip", "*"):
            continue
        q = 1.0
        for param in params:
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
        return q > 0
    return False


def gzip_json_response(response: Response, accept_encoding: str) -> Response:
    """Gzip a buffered JSON response when the client accepts it; otherwise return it unchanged."""
    if (
        response.direct_passthrough
        or response.is_streamed
        or response.status_code < 200
        or response.status_code >= 300
        or response.mimetype != "application/json"
        or "Content-Encoding" in response.headers
        or not _accepts_gzip(accept_encoding)
    ):
        return response
    body = response.get_data()
    if len(body) < MIN_COMPRESS_BYTES:
        return response
    response.set_data(gzip.compress(body, compresslevel=6))
    response.headers["Content-Encoding"] = "gzip"
    response.vary.add("Accept-Encoding")
    return response
