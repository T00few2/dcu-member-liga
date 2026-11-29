"""Per-race ride stats behind the Frontsvin, Hjulslikker and Wattmonster badges.

Frontsvin and Hjulslikker come from Zwift live-data samples taken while the race
runs. Cloud Functions give no reliable background worker, so sampling happens
inside requests: the live-race views call ``GET /races/<id>/ride-stats?live=1``,
and that request takes a sample of every subgroup when one is due. Totals live
in ``race_draft_stats/{raceId}``. Data therefore only exists for races where a
live view was open while the race ran (the broadcast overlay is enough).

Wattmonster comes from official race-results ``sensorData.avgWatts``, stored on
each result row as ``avgWatts`` (see ``ZwiftFetcher``).

Definitions:
- Hjulslikker: most energy saved in the draft, sum of ``draftSavings`` (W) x dt.
- Frontsvin: most time with ``draftSavings`` under ``FRONT_DRAFT_MAX_W`` while
  riding in a group of at least ``GROUP_MIN_SIZE``. Without the group condition a
  dropped rider riding alone (draft 0) would win.
- Wattmonster: highest official race-average watts among finishers. Virtual
  power is excluded.

Only riding between the subgroup's start (``eventSubgroupStart``) and the
rider's own finish is counted. Sampling itself begins in the 30-minute lead-in so
the baseline is ready, but rolling around in the pens never counts, and nothing
counts once a rider is in the official race-results or a result row with a
finish time.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from services.race_structure import race_category_labels
from services.results.constants import RACE_STATUS_XFER

logger = logging.getLogger(__name__)

COLLECTION = 'race_draft_stats'

# Sampling cadence. 6 subgroups at 3 s is about 120 live-data calls per minute.
SAMPLE_INTERVAL_SEC = float(os.environ.get('RIDE_STATS_SAMPLE_INTERVAL_SEC') or 3.0)
# A longer gap between two samples of one rider is not integrated (no viewer was
# open, or the rider dropped out of the feed). Prevents extrapolating minutes of
# draft from one reading.
MAX_SAMPLE_GAP_SEC = 15.0
GROUP_GAP_M = 50.0  # same default as the frontend clustering (cluster.ts)
GROUP_MIN_SIZE = 3
FRONT_DRAFT_MAX_W = 5.0

# Badge thresholds.
FRONTSVIN_MIN_FRONT_SEC = 60.0
HJULSLIKKER_MIN_KJ = 1.0
LIVE_AVG_MIN_SAMPLED_SEC = 120.0

# Zwift world time runs this many seconds behind Unix time.
ZWIFT_WORLD_EPOCH_OFFSET_SEC = 1414016074.397
_UNIX_SECONDS_MIN = 1.5e9  # mid-2017; world time will not reach this until ~2061

_VIRTUAL_POWER_MARKERS = ('VIRTUAL', 'ZPOWER', 'ESTIMATED')

_RIDER_FIELDS = ('sampledSec', 'draftJ', 'powerJ', 'groupSec', 'frontSec', 'frontJ')


# ---------------------------------------------------------------------------
# Sampling (pure)
# ---------------------------------------------------------------------------

def _num(value: Any) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return 0.0
    return n if n == n else 0.0  # NaN -> 0


def as_of_seconds(value: Any) -> float | None:
    """Zwift ``asOf`` as Unix epoch seconds.

    Live-data ``asOf`` is Zwift world time (seconds since the Zwift epoch,
    about 3.8e8 in 2026), not Unix time, so it gets ``ZWIFT_WORLD_EPOCH_OFFSET_SEC``
    added before it is compared with ``eventSubgroupStart``. Milliseconds
    (above 1e11) are divided by 1000 first. Values that already look like Unix
    seconds are kept.
    """
    n = _num(value)
    if n <= 0:
        return None
    if n > 1e11:  # milliseconds
        n /= 1000.0
    if n >= _UNIX_SECONDS_MIN:  # already Unix seconds
        return n
    if n > 1e8:  # Zwift world time
        return n + ZWIFT_WORLD_EPOCH_OFFSET_SEC
    return None


def row_distance_m(row: dict[str, Any]) -> float | None:
    """Race-cumulative distance, same preference order as the frontend."""
    total = _num(row.get('totalDistanceInMeters'))
    if total > 0:
        return total
    route_cm = _num(row.get('routeDistanceInCentimeters'))
    if route_cm > 0:
        return route_cm / 100.0
    return None


def group_sizes(rows: Iterable[dict[str, Any]], gap_m: float = GROUP_GAP_M) -> dict[str, int]:
    """userId -> size of the distance cluster the rider rides in."""
    positioned = []
    for row in rows:
        uid = str(row.get('userId') or '').strip()
        dist = row_distance_m(row)
        if uid and dist is not None:
            positioned.append((dist, uid))
    positioned.sort()
    sizes: dict[str, int] = {}
    cluster: list[str] = []
    prev: float | None = None
    for dist, uid in positioned:
        if prev is not None and dist - prev > gap_m:
            for member in cluster:
                sizes[member] = len(cluster)
            cluster = []
        cluster.append(uid)
        prev = dist
    for member in cluster:
        sizes[member] = len(cluster)
    return sizes


def _empty_rider(
    zwift_id: str | None,
    name: str | None,
    subgroup_id: str,
    profile_category: str | None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {field: 0.0 for field in _RIDER_FIELDS}
    rec['zwiftId'] = zwift_id
    rec['name'] = name
    rec['subgroupId'] = subgroup_id
    rec['profileCategory'] = profile_category
    rec['lastAsOf'] = None
    rec['finished'] = False
    return rec


def fold_sample(
    riders: dict[str, dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    subgroup_id: str,
    registered: dict[str, dict[str, Any]],
    now_s: float,
    name_for: Callable[[dict[str, Any] | None], str | None] = lambda _p: None,
    category_for: Callable[[dict[str, Any] | None], str | None] = lambda _p: None,
    start_s: float | None = None,
    finished: set[str] | frozenset[str] = frozenset(),
) -> int:
    """Add one live-data snapshot of a subgroup to the per-rider totals.

    ``riders`` is keyed by Zwift userId and updated in place. Groups are built
    from all rows; totals are only kept for registered riders. A row whose
    ``asOf`` has not moved since the last sample is skipped, so repeated or
    concurrent samples never count the same reading twice.

    Only time after ``start_s`` (the subgroup start, epoch seconds) counts.
    Riders whose userId or zwiftId is in ``finished`` are frozen. Returns the
    number of riders that got a new reading.
    """
    sizes = group_sizes(rows)
    updated = 0
    for row in rows:
        uid = str(row.get('userId') or '').strip()
        if not uid:
            continue
        profile = registered.get(uid)
        if not profile:
            continue
        t = as_of_seconds(row.get('asOf')) or now_s
        zid = str(profile.get('zwiftId') or '').strip() or None
        rec = riders.get(uid)
        if rec is None:
            rec = _empty_rider(zid, name_for(profile), subgroup_id, category_for(profile))
            riders[uid] = rec
        if rec.get('finished') or uid in finished or (zid and zid in finished):
            rec['finished'] = True
            continue
        last = rec.get('lastAsOf')
        if isinstance(last, (int, float)) and t <= last:
            continue
        rec['lastAsOf'] = t
        rec['subgroupId'] = subgroup_id
        updated += 1
        if not isinstance(last, (int, float)):
            continue  # first reading only sets the baseline
        if t - last > MAX_SAMPLE_GAP_SEC:
            continue
        dt = t - max(last, start_s) if start_s is not None else t - last
        if dt <= 0:
            continue  # still before the start
        if _num(row.get('speedInMillimetersPerHour')) <= 0:
            continue  # standing still: pens before the start, or stopped
        draft = max(0.0, _num(row.get('draftSavings')))
        power = max(0.0, _num(row.get('powerOutputInWatts')))
        rec['sampledSec'] += dt
        rec['draftJ'] += draft * dt
        rec['powerJ'] += power * dt
        if sizes.get(uid, 1) >= GROUP_MIN_SIZE:
            rec['groupSec'] += dt
            if draft < FRONT_DRAFT_MAX_W:
                rec['frontSec'] += dt
                rec['frontJ'] += power * dt
    return updated


def round_riders(riders: dict[str, dict[str, Any]]) -> None:
    """Trim float noise before storing."""
    for rec in riders.values():
        for field in _RIDER_FIELDS:
            rec[field] = round(_num(rec.get(field)), 1)


# ---------------------------------------------------------------------------
# Read side (pure)
# ---------------------------------------------------------------------------

def is_virtual_power(power_type: Any) -> bool:
    text = str(power_type or '').upper()
    return any(marker in text for marker in _VIRTUAL_POWER_MARKERS)


def _result_index(race_data: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    """zwiftId -> (category, result row). A transfer row loses to a normal one."""
    index: dict[str, tuple[str, dict[str, Any]]] = {}
    results = race_data.get('results')
    if not isinstance(results, dict):
        return index
    for category, rows in results.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            zid = str(row.get('zwiftId') or '').strip()
            if not zid:
                continue
            is_xfer = str(row.get('raceStatus') or '').upper() == RACE_STATUS_XFER
            if zid in index and is_xfer:
                continue
            index[zid] = (str(category), row)
    return index


def is_finisher(row: dict[str, Any]) -> bool:
    status = str(row.get('raceStatus') or '').upper()
    if status in ('DNF', RACE_STATUS_XFER):
        return False
    return status == 'FIN' or _num(row.get('finishTime')) > 0


def _rider_row(rec: dict[str, Any]) -> dict[str, Any]:
    sampled = _num(rec.get('sampledSec'))
    draft_j = _num(rec.get('draftJ'))
    power_j = _num(rec.get('powerJ'))
    return {
        'kjSaved': round(draft_j / 1000.0, 1),
        'avgDraftW': round(draft_j / sampled) if sampled > 0 else 0,
        'frontSec': round(_num(rec.get('frontSec'))),
        'frontKj': round(_num(rec.get('frontJ')) / 1000.0, 1),
        'groupSec': round(_num(rec.get('groupSec'))),
        'sampledSec': round(sampled),
        'liveAvgWatts': (
            round(power_j / sampled) if sampled >= LIVE_AVG_MIN_SAMPLED_SEC else None
        ),
    }


def _empty_stats_row() -> dict[str, Any]:
    return {
        'kjSaved': 0.0,
        'avgDraftW': 0,
        'frontSec': 0,
        'frontKj': 0.0,
        'groupSec': 0,
        'sampledSec': 0,
        'liveAvgWatts': None,
    }


def _pick(rows: list[dict[str, Any]], key: str, minimum: float) -> dict[str, Any] | None:
    eligible = [
        r for r in rows
        if not r.get('disqualified') and isinstance(r.get(key), (int, float)) and r[key] >= minimum
    ]
    if not eligible:
        return None
    best = max(eligible, key=lambda r: r[key])
    return {'zwiftId': best.get('zwiftId'), 'name': best.get('name'), 'value': best[key]}


def category_badges(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        'frontsvin': _pick(rows, 'frontSec', FRONTSVIN_MIN_FRONT_SEC),
        'hjulslikker': _pick(rows, 'kjSaved', HJULSLIKKER_MIN_KJ),
        'wattmonster': _pick(rows, 'avgWatts', 1),
    }


def build_ride_stats(
    race_id: str,
    race_data: dict[str, Any],
    stats_doc: dict[str, Any] | None,
    *,
    hide_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Public per-category rider stats and the #1 for each badge."""
    hide = {str(x).strip().lower() for x in (hide_ids or set()) if x}
    stats_doc = stats_doc or {}
    tracked = stats_doc.get('riders') if isinstance(stats_doc.get('riders'), dict) else {}
    subgroup_categories = stats_doc.get('subgroupCategories')
    if not isinstance(subgroup_categories, dict):
        subgroup_categories = {}
    results = _result_index(race_data)

    by_category: dict[str, dict[str, dict[str, Any]]] = {}
    uncategorized: list[dict[str, Any]] = []

    def _hidden(*ids: Any) -> bool:
        return any(str(i).strip().lower() in hide for i in ids if i)

    for uid, rec in tracked.items():
        if not isinstance(rec, dict):
            continue
        zid = str(rec.get('zwiftId') or '').strip() or None
        if _hidden(uid, zid):
            if zid:
                hide.add(zid.lower())  # also drop their result-only row below
            continue
        category: str | None = None
        result_row: dict[str, Any] | None = None
        if zid and zid in results:
            category, result_row = results[zid]
        else:
            cats = subgroup_categories.get(str(rec.get('subgroupId') or ''))
            cats = [str(c) for c in cats] if isinstance(cats, list) else []
            profile_cat = str(rec.get('profileCategory') or '').strip()
            if len(cats) == 1:
                category = cats[0]
            elif profile_cat and (not cats or profile_cat in cats):
                # Shared subgroup and no result row yet: the rider's own division.
                category = profile_cat
        row = {
            'userId': uid,
            'zwiftId': zid,
            'name': (result_row or {}).get('name') or rec.get('name'),
            'category': category,
            'disqualified': bool((result_row or {}).get('disqualified')),
            'avgWatts': None,
            **_rider_row(rec),
        }
        if category:
            by_category.setdefault(category, {})[zid or uid] = row
        else:
            uncategorized.append(row)

    for zid, (category, result_row) in results.items():
        if _hidden(zid):
            continue
        rows = by_category.setdefault(category, {})
        row = rows.get(zid)
        if row is None:
            row = {
                'userId': None,
                'zwiftId': zid,
                'name': result_row.get('name'),
                'category': category,
                'disqualified': bool(result_row.get('disqualified')),
                'avgWatts': None,
                **_empty_stats_row(),
            }
            rows[zid] = row
        watts = result_row.get('avgWatts')
        if (
            isinstance(watts, (int, float))
            and watts > 0
            and not is_virtual_power(result_row.get('powerType'))
            and not result_row.get('flaggedCheating')
            and is_finisher(result_row)
        ):
            row['avgWatts'] = int(round(watts))

    categories_out: dict[str, Any] = {}
    for category, rows_map in by_category.items():
        rows = sorted(rows_map.values(), key=lambda r: -r['kjSaved'])
        categories_out[category] = {'riders': rows, 'badges': category_badges(rows)}

    return {
        'raceId': race_id,
        'updatedAt': stats_doc.get('updatedAt'),
        'sampleCount': int(_num(stats_doc.get('sampleCount'))),
        'hasDraftData': bool(tracked),
        'categories': categories_out,
        'uncategorized': uncategorized,
    }


# ---------------------------------------------------------------------------
# Firestore + Zwift I/O
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def resolve_subgroup_categories(
    race_data: dict[str, Any],
    resolve: Callable[[dict[str, Any], str], tuple[str | None, str | None]],
) -> dict[str, list[str]]:
    """subgroupId -> categories riding in it (single mode puts all in one)."""
    out: dict[str, list[str]] = {}
    for category in race_category_labels(race_data):
        try:
            subgroup_id, _err = resolve(race_data, category)
        except Exception:
            logger.warning('ride-stats: subgroup resolution failed for %s', category, exc_info=True)
            continue
        if subgroup_id:
            cats = out.setdefault(str(subgroup_id), [])
            if category not in cats:
                cats.append(category)
    return out


def finished_ids_from_results(race_data: dict[str, Any]) -> set[str]:
    """zwiftIds with a finish in the stored (provisional) results."""
    return {zid for zid, (_cat, row) in _result_index(race_data).items() if is_finisher(row)}


def sample_race(
    db: Any,
    race_id: str,
    *,
    subgroup_categories: dict[str, list[str]],
    fetch_rows: Callable[[str], list[dict[str, Any]]],
    registered: dict[str, dict[str, Any]],
    name_for: Callable[[dict[str, Any] | None], str | None],
    category_for: Callable[[dict[str, Any] | None], str | None] = lambda _p: None,
    subgroup_starts: dict[str, float | None] | None = None,
    finished_for: Callable[[str], set[str]] = lambda _sg: set(),
    now_s: float | None = None,
) -> bool:
    """Take one sample of every subgroup and fold it into Firestore.

    Returns False when another request (or instance) sampled too recently.
    """
    from google.cloud import firestore as gc_firestore  # local: keeps tests light

    now_s = time.time() if now_s is None else now_s
    ref = db.collection(COLLECTION).document(race_id)

    snapshot = ref.get()
    current = snapshot.to_dict() if snapshot.exists else {}
    if now_s - _num((current or {}).get('lastSampleAt')) < SAMPLE_INTERVAL_SEC * 0.8:
        return False

    starts = subgroup_starts or {}
    rows_by_subgroup: dict[str, list[dict[str, Any]]] = {}
    finished_by_subgroup: dict[str, set[str]] = {}
    for subgroup_id in subgroup_categories:
        start_s = starts.get(subgroup_id)
        if start_s is not None and now_s < start_s - 60:
            continue  # nothing can count yet; spare the Zwift call
        try:
            rows_by_subgroup[subgroup_id] = fetch_rows(subgroup_id)
        except Exception:
            logger.warning('ride-stats: live-data fetch failed for %s', subgroup_id, exc_info=True)
            continue
        if start_s is None or now_s >= start_s:
            try:
                finished_by_subgroup[subgroup_id] = set(finished_for(subgroup_id))
            except Exception:
                logger.warning('ride-stats: finisher lookup failed for %s', subgroup_id, exc_info=True)

    @gc_firestore.transactional
    def _apply(transaction: Any) -> bool:
        snap = ref.get(transaction=transaction)
        data = snap.to_dict() if snap.exists else {}
        data = data or {}
        if now_s - _num(data.get('lastSampleAt')) < SAMPLE_INTERVAL_SEC * 0.8:
            return False
        riders = data.get('riders') if isinstance(data.get('riders'), dict) else {}
        for subgroup_id, rows in rows_by_subgroup.items():
            fold_sample(
                riders,
                rows,
                subgroup_id=subgroup_id,
                registered=registered,
                now_s=now_s,
                name_for=name_for,
                category_for=category_for,
                start_s=starts.get(subgroup_id),
                finished=finished_by_subgroup.get(subgroup_id, set()),
            )
        round_riders(riders)
        transaction.set(ref, {
            'raceId': race_id,
            'lastSampleAt': now_s,
            'updatedAt': _now_iso(),
            'sampleCount': int(_num(data.get('sampleCount'))) + 1,
            'intervalSec': SAMPLE_INTERVAL_SEC,
            'subgroupCategories': subgroup_categories,
            'subgroupStarts': {k: v for k, v in starts.items() if v is not None},
            'riders': riders,
        })
        return True

    return bool(_apply(db.transaction()))


def load_stats_doc(db: Any, race_id: str) -> dict[str, Any] | None:
    snap = db.collection(COLLECTION).document(race_id).get()
    if not getattr(snap, 'exists', False):
        return None
    data = snap.to_dict()
    return data if isinstance(data, dict) else None
