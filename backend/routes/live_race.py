"""Public endpoints for the /live-race page."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone, timedelta
from typing import Any

import pytz
from flask import Blueprint, jsonify, request

from extensions import db, get_zwift_service, get_zwift_game_service
from routes import races as races_mod
from routes.races import resolve_signup_subgroup_id
from utils.rate_limit import allow, client_ip
from services.stream_riders import stream_rider_hide_ids
from services import ride_stats
from services import shared_state
from services.results.constants import (
    AUTO_ACTIVATE_LEAD_MINUTES,
    CATEGORY_FILTER_ALL,
    DEFAULT_PROVISIONAL_REFRESH_SECONDS,
    FETCH_MODE_FINISHERS,
    MAX_LIVE_RACE_WINDOW_MINUTES,
    MIN_PROVISIONAL_REFRESH_SECONDS,
    RESULTS_PHASE_FINALIZED,
    RESULTS_PHASE_PROVISIONAL,
)
from services.results_processor import ResultsProcessor

logger = logging.getLogger(__name__)

_COPENHAGEN_TZ = pytz.timezone('Europe/Copenhagen')

live_race_bp = Blueprint('live_race', __name__)

_LIVE_RIDERS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SEC = 2.0
_CACHE_EVICT_AFTER_SEC = 300.0  # evict live-riders entries idle for 5 minutes

# Who the registered riders are, shared by all servers: building it reads every user, which
# each of the hundreds of servers started on a race night used to do for itself.
_REGISTERED_RIDERS_KEY = 'registered-riders'
_REGISTERED_RIDERS_TTL_SEC = 600.0

# One results refresh at a time across all servers. A refresh takes about 20 s (39 s at
# most on 16 Dec 2026); after this long a server that died no longer blocks the others.
_REFRESH_HOLD_SEC = 90.0

# Raw live-data rows per subgroup, shared by live-riders and ride-stats sampling
# so both never hit Zwift for the same subgroup within the TTL.
_LIVE_ROWS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_LIVE_ROWS_LOCK = threading.Lock()

# race_id -> (cached_at, subgroupId -> categories, subgroupId -> start epoch s)
_SUBGROUP_CONTEXT_CACHE: dict[str, tuple[float, dict[str, list[str]], dict[str, float | None]]] = {}
_SUBGROUP_CONTEXT_TTL_SEC = 600.0

# subgroupId -> (cached_at, userIds in official race-results)
_FINISHERS_CACHE: dict[str, tuple[float, set[str]]] = {}
_FINISHERS_TTL_SEC = 30.0

_RIDE_STATS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_RIDE_STATS_TTL_SEC = 2.0
_RIDE_STATS_LAST_SAMPLE: dict[str, float] = {}
_RIDE_STATS_LOCKS: dict[str, threading.Lock] = {}

_REFRESH_LOCKS: dict[str, threading.Lock] = {}
_REFRESH_LOCKS_GUARD = threading.Lock()


def _evict_stale_cache_entries() -> None:
    now = time.time()
    for key in [k for k, (ts, _) in _LIVE_RIDERS_CACHE.items() if now - ts > _CACHE_EVICT_AFTER_SEC]:
        _LIVE_RIDERS_CACHE.pop(key, None)


def _fetch_live_rows(subgroup_id: str) -> list[dict[str, Any]]:
    """Trimmed live-data rows for a subgroup, cached for _CACHE_TTL_SEC."""
    now = time.time()
    with _LIVE_ROWS_LOCK:
        cached = _LIVE_ROWS_CACHE.get(subgroup_id)
        if cached and (now - cached[0]) < _CACHE_TTL_SEC:
            return cached[1]
    rows = get_zwift_service().get_live_riders(subgroup_id)
    with _LIVE_ROWS_LOCK:
        _LIVE_ROWS_CACHE[subgroup_id] = (time.time(), rows)
        for key in [k for k, (ts, _) in _LIVE_ROWS_CACHE.items() if now - ts > _CACHE_EVICT_AFTER_SEC]:
            _LIVE_ROWS_CACHE.pop(key, None)
    return rows


def _get_registered_riders() -> dict[str, dict[str, Any]]:
    """Registered riders by zwiftId, zwiftUserId and connected Zwift user id."""
    if not db:
        return {}
    riders = shared_state.cached(
        db, _REGISTERED_RIDERS_KEY, _REGISTERED_RIDERS_TTL_SEC, _build_registered_riders
    )
    registered: dict[str, dict[str, Any]] = {}
    for rider in riders:
        for key in rider['ids']:
            registered[key] = rider
    return registered


# Everything `_build_registered_riders` reads. The rest of a user (mostly the power curve)
# is ten times as large.
_REGISTERED_RIDER_FIELDS = [
    'registration.status', 'zwiftId', 'zwiftUserId', 'connections.zwift.userId',
    'firstName', 'lastName', 'name', 'club', 'team', 'ligaCategory',
]


def _build_registered_riders() -> list[dict[str, Any]]:
    """One small row per registered rider: ids, name, club and division."""
    riders: list[dict[str, Any]] = []
    categories = races_mod._ranking_categories()
    for doc in db.collection('users').select(_REGISTERED_RIDER_FIELDS).stream():
        data = doc.to_dict() or {}
        reg = data.get('registration') or {}
        if reg.get('status') != 'complete':
            continue
        zid = data.get('zwiftId')
        zuid = data.get('zwiftUserId')
        conn = data.get('connections') if isinstance(data.get('connections'), dict) else {}
        zwift_conn = conn.get('zwift') if isinstance(conn.get('zwift'), dict) else {}
        conn_user_id = zwift_conn.get('userId')
        riders.append({
            'ids': [str(i) for i in (zid, zuid, conn_user_id) if i],
            'zwiftId': str(zid) if zid else None,
            'name': _public_name(data),
            'club': _public_club(data),
            'category': races_mod._resolve_effective_user_category(
                data.get('ligaCategory'), categories
            ) or None,
        })
    return riders


def _public_name(profile: dict[str, Any] | None) -> str | None:
    if not profile:
        return None
    first = str(profile.get('firstName') or profile.get('name') or '').strip()
    last = str(profile.get('lastName') or '').strip()
    full = f'{first} {last}'.strip()
    return full or None


def _public_club(profile: dict[str, Any] | None) -> str | None:
    if not profile:
        return None
    club = profile.get('club') or profile.get('team')
    if isinstance(club, str) and club.strip():
        return club.strip()
    return None


def _parse_race_date(date_val: Any) -> datetime | None:
    if date_val is None:
        return None
    if isinstance(date_val, datetime):
        return date_val if date_val.tzinfo else date_val.replace(tzinfo=timezone.utc)
    # Firestore Timestamp proto or similar object with .seconds
    if hasattr(date_val, 'seconds') and not isinstance(date_val, str):
        return datetime.fromtimestamp(date_val.seconds, tz=timezone.utc)
    # Date stored as a plain map {"seconds": ..., "nanoseconds": ...}
    if isinstance(date_val, dict) and 'seconds' in date_val:
        try:
            return datetime.fromtimestamp(float(date_val['seconds']), tz=timezone.utc)
        except (TypeError, ValueError):
            return None
    if isinstance(date_val, str):
        try:
            dt = datetime.fromisoformat(date_val.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                # Stored as Copenhagen local time with no timezone suffix — localize properly (handles CEST/CET DST)
                dt = _COPENHAGEN_TZ.localize(dt)
            return dt.astimezone(timezone.utc)
        except (ValueError, AttributeError):
            return None
    return None


def _get_refresh_lock(race_id: str) -> threading.Lock:
    with _REFRESH_LOCKS_GUARD:
        lock = _REFRESH_LOCKS.get(race_id)
        if lock is None:
            lock = threading.Lock()
            _REFRESH_LOCKS[race_id] = lock
        return lock


def _get_active_race_id() -> str | None:
    if not db:
        return None
    state_doc = db.collection('liveRaceState').document('active').get()
    if not state_doc.exists:
        return None
    race_id = str((state_doc.to_dict() or {}).get('raceId') or '').strip()
    return race_id or None


def _live_window_minutes(race_data: dict[str, Any]) -> int:
    """Effective live-refresh window. Hard-capped at MAX_LIVE_RACE_WINDOW_MINUTES.

    Honors a shorter configured windowDurationMinutes (so a 60-minute crit stops
    refreshing at 1h), and falls back to the cap when nothing is configured.
    """
    automation = race_data.get('resultsAutomation')
    if not isinstance(automation, dict):
        automation = {}
    try:
        configured = int(automation.get('windowDurationMinutes') or 0)
    except (TypeError, ValueError):
        configured = 0
    if configured <= 0:
        return MAX_LIVE_RACE_WINDOW_MINUTES
    return min(configured, MAX_LIVE_RACE_WINDOW_MINUTES)


def _polling_interval_seconds(race_data: dict[str, Any]) -> int:
    """Resolve the provisional refresh interval, clamped to a safe server-side floor."""
    automation = race_data.get('resultsAutomation')
    if not isinstance(automation, dict):
        automation = {}
    raw = automation.get('pollingIntervalSeconds')
    value: int = DEFAULT_PROVISIONAL_REFRESH_SECONDS
    if raw is not None:
        try:
            parsed = int(raw)
            if parsed > 0:
                value = parsed
        except (TypeError, ValueError):
            pass
    return max(value, MIN_PROVISIONAL_REFRESH_SECONDS)


def _is_past_live_window(race_data: dict[str, Any], now: datetime) -> bool:
    race_date = _parse_race_date(race_data.get('date'))
    if race_date is None:
        return False
    window_end = race_date + timedelta(minutes=_live_window_minutes(race_data))
    return now > window_end


def _cooldown_remaining_seconds(
    race_data: dict[str, Any],
    now: datetime,
    last_started: float | None = None,
) -> tuple[int, datetime | None]:
    """Return (seconds until eligible, start of the last refresh).

    The interval runs from when the last refresh *started*, when that is known: only one
    server refreshes at a time, so counting from its end would add the 20 seconds it takes
    to every interval. Results stored by anything else (an admin) count from their own time.
    """
    interval = _polling_interval_seconds(race_data)
    last_update = _parse_race_date(race_data.get('provisionalUpdatedAt'))
    if last_started:
        started = datetime.fromtimestamp(last_started, tz=timezone.utc)
        if last_update is None or last_update - started < timedelta(seconds=_REFRESH_HOLD_SEC):
            last_update = started
    if last_update is None:
        return 0, None
    elapsed = (now - last_update).total_seconds()
    remaining = max(0, int(interval - elapsed))
    return remaining, last_update


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _live_window_bounds(race_date: datetime) -> tuple[datetime, datetime]:
    """Inclusive live window: start minus lead-in through start plus hard cap."""
    return (
        race_date - timedelta(minutes=AUTO_ACTIVATE_LEAD_MINUTES),
        race_date + timedelta(minutes=MAX_LIVE_RACE_WINDOW_MINUTES),
    )


def _auto_activate_if_due(
    *,
    disabled_at: datetime | None = None,
) -> tuple[str, dict[str, Any], str] | None:
    """If a scheduled race is in its live window, write it to liveRaceState/active.

    When ``disabled_at`` is set (admin deactivated live mode), skip races whose
    live-window start is at or before that timestamp so the current race stays
    off, while a later race still auto-opens.
    """
    if not db:
        return None
    now = _now_utc()
    # Avoid order_by: it silently drops documents with incompatible/missing date types.
    best: tuple[datetime, str, dict[str, Any]] | None = None
    for doc in db.collection('races').stream():
        race_data = doc.to_dict() or {}
        race_date = _parse_race_date(race_data.get('date'))
        if race_date is None:
            continue
        window_start, window_end = _live_window_bounds(race_date)
        if not (window_start <= now <= window_end):
            continue
        if disabled_at is not None and window_start <= disabled_at:
            continue
        # Prefer the most recently started race (highest race_date ≤ now)
        if best is None or race_date > best[0]:
            best = (race_date, doc.id, race_data)
    if best:
        _, race_id, race_data = best
        activated_at = now.isoformat()
        db.collection('liveRaceState').document('active').set(
            {
                'raceId': race_id,
                'activatedAt': activated_at,
                'activatedBy': 'auto',
                'manualDisabled': False,
            }
        )
        return race_id, race_data, activated_at
    return None


# Every race field `_serialize_race_summary` reads. Leaves out the results, which are nearly
# all of a finished race's document.
_RACE_SUMMARY_FIELDS = [
    'name', 'routeId', 'routeName', 'map', 'laps', 'totalDistance', 'totalElevation', 'date',
    'eventMode', 'eventConfiguration', 'singleModeCategories', 'raceGroups', 'sprints',
    'selectedSegments', 'subgroupId', 'resultsPhase', 'resultsAutomation',
]


def _serialize_race_summary(race_id: str, race_data: dict[str, Any], activated_at: Any = None) -> dict[str, Any]:
    event_config = race_data.get('eventConfiguration')
    configs_out: list[dict[str, Any]] = []
    if isinstance(event_config, list):
        for cfg in event_config:
            if not isinstance(cfg, dict):
                continue
            configs_out.append(
                {
                    'customCategory': cfg.get('customCategory'),
                    'subgroupId': cfg.get('subgroupId'),
                    'eventId': cfg.get('eventId'),
                    'laps': cfg.get('laps'),
                    'sprints': cfg.get('sprints'),
                }
            )
    race_groups_out: list[dict[str, Any]] = []
    race_groups = race_data.get('raceGroups')
    if isinstance(race_groups, list):
        for group in race_groups:
            if not isinstance(group, dict):
                continue
            cats_out: list[dict[str, Any]] = []
            for cat in group.get('categories') or []:
                if not isinstance(cat, dict):
                    continue
                cats_out.append(
                    {
                        'category': cat.get('category'),
                        'laps': cat.get('laps'),
                        'sprints': cat.get('sprints'),
                        'segmentType': cat.get('segmentType'),
                    }
                )
            race_groups_out.append(
                {
                    'id': group.get('id'),
                    'name': group.get('name'),
                    'eventId': group.get('eventId'),
                    'laps': group.get('laps'),
                    'sprints': group.get('sprints'),
                    'segmentType': group.get('segmentType'),
                    'categories': cats_out,
                }
            )

    return {
        'id': race_id,
        'name': race_data.get('name'),
        'routeId': race_data.get('routeId'),
        'routeName': race_data.get('routeName'),
        'map': race_data.get('map'),
        'laps': race_data.get('laps'),
        'totalDistance': race_data.get('totalDistance'),
        'totalElevation': race_data.get('totalElevation'),
        'date': race_data.get('date'),
        'eventMode': race_data.get('eventMode'),
        'eventConfiguration': configs_out,
        'singleModeCategories': race_data.get('singleModeCategories'),
        'raceGroups': race_groups_out,
        'sprints': race_data.get('sprints'),
        'selectedSegments': race_data.get('selectedSegments'),
        'subgroupId': race_data.get('subgroupId'),
        'activatedAt': activated_at,
        'resultsPhase': race_data.get('resultsPhase'),
        'resultsAutomation': race_data.get('resultsAutomation')
        if isinstance(race_data.get('resultsAutomation'), dict)
        else None,
    }


@live_race_bp.route('/live-race/current', methods=['GET'])
def get_live_race_current():
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    state_ref = db.collection('liveRaceState').document('active')
    state_doc = state_ref.get()
    if not state_doc.exists:
        result = _auto_activate_if_due()
        if result:
            race_id, race_data, activated_at = result
            return jsonify(_serialize_race_summary(race_id, race_data, activated_at)), 200
        return '', 204

    state = state_doc.to_dict() or {}
    race_id = str(state.get('raceId') or '').strip()
    if not race_id:
        # Admin deactivate keeps the current race off (window already started)
        # but a later race whose window starts after activatedAt still opens.
        disabled_at = None
        if bool(state.get('manualDisabled')):
            disabled_at = _parse_race_date(state.get('activatedAt'))
            if disabled_at is None:
                return '', 204
        result = _auto_activate_if_due(disabled_at=disabled_at)
        if result:
            race_id, race_data, activated_at = result
            return jsonify(_serialize_race_summary(race_id, race_data, activated_at)), 200
        return '', 204

    race_doc = db.collection('races').document(race_id).get()
    if not race_doc.exists:
        return '', 204

    race_data = race_doc.to_dict() or {}
    activated_at = state.get('activatedAt')
    return jsonify(_serialize_race_summary(race_id, race_data, activated_at)), 200


@live_race_bp.route('/live-race/upcoming', methods=['GET'])
def get_upcoming_race():
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    now = datetime.now(timezone.utc)
    # Avoid order_by: it silently drops documents with incompatible/missing date types.
    best: tuple[datetime, str, dict[str, Any]] | None = None
    for doc in db.collection('races').select(_RACE_SUMMARY_FIELDS).stream():
        race_data = doc.to_dict() or {}
        race_date = _parse_race_date(race_data.get('date'))
        if race_date and race_date > now:
            if best is None or race_date < best[0]:
                best = (race_date, doc.id, race_data)

    if best:
        _, race_id, race_data = best
        return jsonify(_serialize_race_summary(race_id, race_data)), 200
    return '', 204


@live_race_bp.route('/live-race/clubs', methods=['GET'])
def get_live_race_clubs():
    """Public zwiftId → club map for registered riders (used by live results)."""
    if not db:
        return jsonify({'error': 'DB not available'}), 500
    registered = _get_registered_riders()
    clubs: dict[str, str] = {}
    for profile in registered.values():
        if not isinstance(profile, dict):
            continue
        zid = str(profile.get('zwiftId') or '').strip()
        club = profile.get('club')
        if zid and club:
            clubs[zid] = club
    return jsonify({'clubs': clubs}), 200


@live_race_bp.route('/live-race/active/results/refresh', methods=['POST'])
def refresh_active_race_results():
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    if not allow(f"live-refresh:{client_ip()}", limit=20, window_seconds=60):
        return jsonify({'status': 'skipped'}), 200

    race_id = _get_active_race_id()
    if not race_id:
        return jsonify({'status': 'noop'}), 200

    race_ref = db.collection('races').document(race_id)
    race_doc = race_ref.get()
    if not race_doc.exists:
        return jsonify({'status': 'noop'}), 200

    race_data = race_doc.to_dict() or {}
    if str(race_data.get('resultsPhase') or '').strip().lower() == RESULTS_PHASE_FINALIZED:
        return jsonify({'status': 'noop'}), 200

    now = datetime.now(timezone.utc)
    if _is_past_live_window(race_data, now):
        return jsonify({'status': 'noop'}), 200

    interval_seconds = _polling_interval_seconds(race_data)
    claim_name = f'results-refresh:{race_id}'
    last_started = shared_state.last_started(db, claim_name)
    remaining, last_update = _cooldown_remaining_seconds(race_data, now, last_started)
    if remaining > 0 and last_update is not None:
        next_eligible = last_update + timedelta(seconds=interval_seconds)
        return jsonify({
            'status': 'skipped',
            'nextEligibleAt': next_eligible.isoformat(),
        }), 200

    lock = _get_refresh_lock(race_id)
    if not lock.acquire(blocking=False):
        next_eligible = (last_update or now) + timedelta(seconds=interval_seconds)
        return jsonify({
            'status': 'skipped',
            'nextEligibleAt': next_eligible.isoformat(),
        }), 200

    claim = None
    try:
        # The lock above only covers this server; the claim covers all of them.
        claim = shared_state.try_claim(
            db, claim_name, hold_seconds=_REFRESH_HOLD_SEC, min_interval=interval_seconds
        )
        if claim is None:
            return jsonify({
                'status': 'skipped',
                'nextEligibleAt': (now + timedelta(seconds=interval_seconds)).isoformat(),
            }), 200

        # The race may have been finalized since it was read above.
        race_doc = race_ref.get()
        race_data = (race_doc.to_dict() or {}) if race_doc.exists else {}
        if not race_data or (
            str(race_data.get('resultsPhase') or '').strip().lower() == RESULTS_PHASE_FINALIZED
        ):
            return jsonify({'status': 'noop'}), 200

        processor = ResultsProcessor(db, get_zwift_service(), get_zwift_game_service())
        processor.process_race_results(
            race_id,
            fetch_mode=FETCH_MODE_FINISHERS,
            category_filter=CATEGORY_FILTER_ALL,
            results_phase=RESULTS_PHASE_PROVISIONAL,
        )

        updated_doc = race_ref.get()
        updated_data = updated_doc.to_dict() if updated_doc.exists else {}
        provisional_updated_at = updated_data.get('provisionalUpdatedAt')
        parsed_update = _parse_race_date(provisional_updated_at) or now
        next_eligible = max(now + timedelta(seconds=interval_seconds), parsed_update)
        return jsonify({
            'status': 'updated',
            'provisionalUpdatedAt': parsed_update.isoformat(),
            'nextEligibleAt': next_eligible.isoformat(),
        }), 200
    except Exception as exc:
        logger.exception('active live-race results refresh failed for race %s', race_id)
        return jsonify({'status': 'error', 'message': str(exc)}), 500
    finally:
        shared_state.release(db, claim)
        lock.release()


@live_race_bp.route('/races/<race_id>/live-riders', methods=['GET'])
def get_live_riders_for_race(race_id: str):
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    category = str(request.args.get('cat') or 'A').strip()
    race_doc = db.collection('races').document(race_id).get()
    if not race_doc.exists:
        return jsonify({'message': 'Race not found'}), 404

    race_data = race_doc.to_dict() or {}

    try:
        subgroup_id, err = resolve_signup_subgroup_id(
            race_data, category, get_zwift_service()
        )
    except Exception as exc:
        logger.exception('subgroup resolution failed for race %s cat=%s', race_id, category)
        return jsonify({'message': str(exc)}), 502
    if not subgroup_id:
        msg = err or f'No subgroupId for category {category!r}'
        return jsonify({'message': msg}), 404

    hide_ids = stream_rider_hide_ids(race_id)
    hide_key = ",".join(sorted(hide_ids))
    cache_key = f'{race_id}:{subgroup_id}:{category}:{hide_key}'
    now = time.time()
    cached = _LIVE_RIDERS_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _CACHE_TTL_SEC:
        return jsonify(cached[1]), 200

    _evict_stale_cache_entries()

    try:
        raw_rows = _fetch_live_rows(str(subgroup_id))
    except Exception as exc:
        logger.exception('live-riders fetch failed for subgroup %s', subgroup_id)
        return jsonify({'message': str(exc)}), 502

    registered = _get_registered_riders()
    riders_out: list[dict[str, Any]] = []
    max_as_of = 0

    for row in raw_rows:
        user_id = str(row.get('userId') or '').strip()
        if user_id.lower() in hide_ids:
            continue
        profile = registered.get(user_id)
        zwift_id = str(profile.get('zwiftId')) if profile and profile.get('zwiftId') else None
        riders_out.append(
            {
                'userId': user_id,
                'zwiftId': zwift_id,
                'name': profile.get('name') if profile else None,
                'club': profile.get('club') if profile else None,
                'lap': row.get('lap') or 0,
                'distanceCovered': row.get('distanceCovered') or 0,
                'totalDistanceInMeters': row.get('totalDistanceInMeters'),
                'routeDistanceInCentimeters': row.get('routeDistanceInCentimeters'),
                'powerOutputInWatts': row.get('powerOutputInWatts'),
                'speedInMillimetersPerHour': row.get('speedInMillimetersPerHour'),
                'draftSavings': row.get('draftSavings'),
                'registered': profile is not None,
            }
        )
        as_of = row.get('asOf')
        if isinstance(as_of, (int, float)):
            max_as_of = max(max_as_of, int(as_of))

    payload = {'asOf': max_as_of, 'riders': riders_out}
    _LIVE_RIDERS_CACHE[cache_key] = (now, payload)
    return jsonify(payload), 200


# ---------------------------------------------------------------------------
# Ride stats: Frontsvin / Hjulslikker / Wattmonster
# ---------------------------------------------------------------------------

def _parse_iso_epoch(value: Any) -> float | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _subgroup_starts(
    race_data: dict[str, Any],
    subgroups: dict[str, list[str]],
    zwift: Any,
) -> dict[str, float | None]:
    """subgroupId -> eventSubgroupStart (epoch s), falling back to the race date."""
    starts: dict[str, float | None] = {sg: None for sg in subgroups}
    events: dict[str, Any] = {}
    for subgroup_id, categories in subgroups.items():
        for category in categories:
            _sg, event_id, event_secret = races_mod._pick_mode_config_for_user(race_data, category)
            if not event_id:
                continue
            if event_id not in events:
                try:
                    events[event_id] = zwift.get_public_event_info(event_id, event_secret=event_secret) or {}
                except Exception:
                    logger.warning('ride-stats: event info failed for %s', event_id, exc_info=True)
                    events[event_id] = {}
            for sg in events[event_id].get('eventSubgroups') or []:
                if isinstance(sg, dict) and str(sg.get('id')) == subgroup_id:
                    starts[subgroup_id] = _parse_iso_epoch(sg.get('eventSubgroupStart'))
            if starts[subgroup_id] is not None:
                break
    race_date = _parse_race_date(race_data.get('date'))
    for subgroup_id, start in starts.items():
        if start is None and race_date is not None:
            starts[subgroup_id] = race_date.timestamp()
    return starts


def _subgroup_context(
    race_id: str, race_data: dict[str, Any]
) -> tuple[dict[str, list[str]], dict[str, float | None]]:
    now = time.time()
    cached = _SUBGROUP_CONTEXT_CACHE.get(race_id)
    if cached and (now - cached[0]) < _SUBGROUP_CONTEXT_TTL_SEC:
        return cached[1], cached[2]
    zwift = get_zwift_service()
    mapping = ride_stats.resolve_subgroup_categories(
        race_data, lambda data, cat: resolve_signup_subgroup_id(data, cat, zwift)
    )
    starts = _subgroup_starts(race_data, mapping, zwift) if mapping else {}
    if mapping:
        _SUBGROUP_CONTEXT_CACHE[race_id] = (now, mapping, starts)
    return mapping, starts


def _official_finisher_user_ids(subgroup_id: str) -> set[str]:
    """userIds in a subgroup's official race-results, cached for 30 s."""
    now = time.time()
    cached = _FINISHERS_CACHE.get(subgroup_id)
    if cached and (now - cached[0]) < _FINISHERS_TTL_SEC:
        return cached[1]
    payload = get_zwift_service().get_subgroup_race_results(subgroup_id)
    entries = payload.get('entries') if isinstance(payload, dict) else None
    ids = {
        str(e.get('userId')).strip()
        for e in (entries or [])
        if isinstance(e, dict) and e.get('userId')
    }
    _FINISHERS_CACHE[subgroup_id] = (now, ids)
    return ids


def _ride_stats_lock(race_id: str) -> threading.Lock:
    with _REFRESH_LOCKS_GUARD:
        lock = _RIDE_STATS_LOCKS.get(race_id)
        if lock is None:
            lock = threading.Lock()
            _RIDE_STATS_LOCKS[race_id] = lock
        return lock


def _maybe_sample_ride_stats(race_id: str) -> None:
    """Sample all subgroups of the active race if a sample is due. Never raises."""
    now = time.time()
    if now - _RIDE_STATS_LAST_SAMPLE.get(race_id, 0.0) < ride_stats.SAMPLE_INTERVAL_SEC * 0.8:
        return
    if not allow(f"ride-stats:{client_ip()}", limit=40, window_seconds=60):
        return
    lock = _ride_stats_lock(race_id)
    if not lock.acquire(blocking=False):
        return
    try:
        if now - _RIDE_STATS_LAST_SAMPLE.get(race_id, 0.0) < ride_stats.SAMPLE_INTERVAL_SEC * 0.8:
            return
        _RIDE_STATS_LAST_SAMPLE[race_id] = now
        if _get_active_race_id() != race_id:
            return
        # One sample per interval across all servers. Without this every server asks Zwift
        # for every subgroup and all but one throw the answer away. The claim is not held:
        # a slow server never stops the next sample.
        if shared_state.try_claim(
            db,
            f'ride-stats:{race_id}',
            hold_seconds=0,
            min_interval=ride_stats.SAMPLE_INTERVAL_SEC * 0.8,
        ) is None:
            return
        race_doc = db.collection('races').document(race_id).get()
        if not race_doc.exists:
            return
        race_data = race_doc.to_dict() or {}
        if str(race_data.get('resultsPhase') or '').strip().lower() == RESULTS_PHASE_FINALIZED:
            return
        if _is_past_live_window(race_data, _now_utc()):
            return
        race_date = _parse_race_date(race_data.get('date'))
        if race_date and _now_utc() < race_date - timedelta(minutes=AUTO_ACTIVATE_LEAD_MINUTES):
            return
        subgroups, starts = _subgroup_context(race_id, race_data)
        if not subgroups:
            return
        result_finishers = ride_stats.finished_ids_from_results(race_data)

        def _finished_for(subgroup_id: str) -> set[str]:
            return _official_finisher_user_ids(subgroup_id) | result_finishers

        ride_stats.sample_race(
            db,
            race_id,
            subgroup_categories=subgroups,
            fetch_rows=_fetch_live_rows,
            registered=_get_registered_riders(),
            name_for=lambda profile: (profile or {}).get('name'),
            category_for=lambda profile: (profile or {}).get('category'),
            subgroup_starts=starts,
            finished_for=_finished_for,
        )
        _RIDE_STATS_CACHE.pop(race_id, None)
    except Exception:
        logger.exception('ride-stats sampling failed for race %s', race_id)
    finally:
        lock.release()


@live_race_bp.route('/races/<race_id>/ride-stats', methods=['GET'])
def get_race_ride_stats(race_id: str):
    """Per-category draft/pull/watts stats and badge holders for a race.

    ``?live=1`` (sent by the live-race views) also takes a sample when one is
    due, which is what collects the data during the race.
    """
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    if str(request.args.get('live') or '').lower() in ('1', 'true'):
        _maybe_sample_ride_stats(race_id)

    now = time.time()
    cached = _RIDE_STATS_CACHE.get(race_id)
    if cached and (now - cached[0]) < _RIDE_STATS_TTL_SEC:
        return jsonify(cached[1]), 200

    race_doc = db.collection('races').document(race_id).get()
    if not race_doc.exists:
        return jsonify({'message': 'Race not found'}), 404
    try:
        stats_doc = ride_stats.load_stats_doc(db, race_id)
        payload = ride_stats.build_ride_stats(
            race_id,
            race_doc.to_dict() or {},
            stats_doc,
            hide_ids=stream_rider_hide_ids(race_id),
        )
    except Exception as exc:
        logger.exception('ride-stats build failed for race %s', race_id)
        return jsonify({'message': str(exc)}), 500
    _RIDE_STATS_CACHE[race_id] = (now, payload)
    for key in [k for k, (ts, _) in _RIDE_STATS_CACHE.items() if now - ts > _CACHE_EVICT_AFTER_SEC]:
        _RIDE_STATS_CACHE.pop(key, None)
    return jsonify(payload), 200


@live_race_bp.route('/archives/<archive_id>/races/<race_id>/ride-stats', methods=['GET'])
def get_archive_race_ride_stats(archive_id: str, race_id: str):
    """Ride stats for an archived race (/historik). Totals stay in race_draft_stats."""
    if not db:
        return jsonify({'error': 'DB not available'}), 500
    race_doc = (
        db.collection('archives').document(str(archive_id))
        .collection('races').document(str(race_id)).get()
    )
    if not race_doc.exists:
        return jsonify({'message': 'Race not found'}), 404
    try:
        payload = ride_stats.build_ride_stats(
            race_id,
            race_doc.to_dict() or {},
            ride_stats.load_stats_doc(db, race_id),
            hide_ids=stream_rider_hide_ids(race_id),
        )
    except Exception as exc:
        logger.exception('archive ride-stats build failed for %s/%s', archive_id, race_id)
        return jsonify({'message': str(exc)}), 500
    return jsonify(payload), 200
