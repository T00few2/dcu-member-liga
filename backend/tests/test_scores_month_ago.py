"""The scores the rider profile compares with, read from the predictor's dated snapshots."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from services import predictor_snapshots as snapshots

NOW = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)


def _db(**days):
    docs = {day.strip("d").replace("_", "-"): {"riders": riders} for day, riders in days.items()}
    col = SimpleNamespace(document=lambda day: day)
    return SimpleNamespace(
        collection=lambda _name: col,
        get_all=lambda refs: [
            SimpleNamespace(id=d, exists=d in docs, to_dict=lambda d=d: docs.get(d)) for d in refs
        ],
    )


def test_snapshots_hold_every_score_shown_on_the_profile():
    row = {"zwiftId": "1", "rating": 1500.0, "velo2Rating": 510.5, "racingScore": 400, "weightInGrams": 75000}
    assert snapshots.build([row], NOW)["riders"]["1"] == {
        "rating": 1500.0, "velo2Rating": 510.5, "racingScore": 400.0, "weightInGrams": 75000.0}
    unrated = {"zwiftId": "2", "rating": 1500.0, "velo2Rating": None, "racingScore": "N/A"}
    assert snapshots.build([unrated], NOW)["riders"]["2"] == {"rating": 1500.0}


def test_each_score_comes_from_the_snapshot_nearest_30_days_ago():
    db = _db(
        d2026_11_25={"1": {"rating": 1.0}, "4": {"rating": 4.0}},                 # 36 days: too old
        d2026_11_30={"1": {"rating": 2.0, "weightInGrams": 75000.0}},             # 31 days
        d2026_12_04={"1": {"rating": 3.0, "racingScore": 300.0}, "2": {"rating": 9.0}},  # 27 days
        d2026_12_07={"3": {"rating": 5.0}},                                       # 24 days: too recent
    )
    assert snapshots.scores_month_ago(db, NOW) == {
        "1": {"rating": 2.0, "racingScore": 300.0}, "2": {"rating": 9.0}}


def test_no_snapshots_gives_nothing():
    assert snapshots.scores_month_ago(_db(), NOW) == {}
