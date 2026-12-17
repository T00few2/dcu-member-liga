from flask import Blueprint, request, jsonify
from firebase_admin import firestore, auth
from extensions import db
from authz import require_admin, verify_user_token, AuthzError
import uuid
import random
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from services import shared_state
from services.user_service import User, UserService
from services.liga_categories_core import verification_category_names
from services.weight_verification import (
    WeightSubmitError,
    apply_review_weigh_in_date,
    choose_weight_verification_for_race,
    copenhagen_today,
    load_weight_verification_valid_days,
    parse_calendar_date,
    parse_weigh_in_date,
    prepare_weight_submit,
    should_skip_weight_sampling,
)
from services.request_models import (
    ReviewVerificationRequest,
    SubmitVerificationRequest,
    TriggerVerificationRequest,
    WeightValidDaysRequest,
    parse_body,
)

import logging

logger = logging.getLogger(__name__)

verification_bp = Blueprint('verification', __name__)

# How long a rider's public weight status on a race page may lag behind an admin's decision.
PUBLIC_WEIGHT_STATUS_TTL_SECONDS = 120


def _parse_race_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    raw = str(value or '').strip()
    if not raw:
        return None
    try:
        if raw.endswith('Z'):
            return datetime.fromisoformat(raw.replace('Z', '+00:00'))
        parsed = datetime.fromisoformat(raw)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            parsed = datetime.strptime(raw, fmt)
            return parsed.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _pick_weight_requests(user_dict: dict[str, Any]) -> list[dict[str, Any]]:
    verification = user_dict.get("verification") if isinstance(user_dict, dict) else {}
    if not isinstance(verification, dict):
        return []

    history = verification.get("history")
    current = verification.get("currentRequest")
    candidates: list[dict[str, Any]] = []
    if isinstance(history, list):
        for req in history:
            if isinstance(req, dict) and str(req.get("type") or "").strip().lower() == "weight":
                candidates.append(dict(req))
    if isinstance(current, dict) and str(current.get("type") or "").strip().lower() == "weight":
        candidates.append(dict(current))
    return candidates


def _collect_finish_race_map() -> dict[str, list[tuple[str, datetime | None]]]:
    rider_races: dict[str, list[tuple[str, datetime | None]]] = {}
    if not db:
        return rider_races

    for race_doc in db.collection("races").stream():
        race = race_doc.to_dict() or {}
        race_id = str(race_doc.id or "").strip()
        if not race_id:
            continue
        race_dt = _parse_race_datetime(race.get("date")) or _parse_race_datetime(race.get("resultsUpdatedAt"))
        results = race.get("results")
        if not isinstance(results, dict):
            continue
        for riders in results.values():
            if not isinstance(riders, list):
                continue
            for rider in riders:
                if not isinstance(rider, dict):
                    continue
                zid = str(rider.get("zwiftId") or "").strip()
                finish_time = int(rider.get("finishTime") or 0)
                if not zid or finish_time <= 0:
                    continue
                rider_races.setdefault(zid, []).append((race_id, race_dt))

    for zid, entries in rider_races.items():
        entries.sort(key=lambda item: item[1] or datetime.min.replace(tzinfo=timezone.utc))
        rider_races[zid] = entries
    return rider_races


def _infer_request_race_id(
    *,
    zwift_id: str,
    requested_at: Any,
    rider_races: dict[str, list[tuple[str, datetime | None]]],
) -> str | None:
    requested_dt = _parse_race_datetime(requested_at)
    if not requested_dt:
        return None
    if requested_dt.tzinfo is None:
        requested_dt = requested_dt.replace(tzinfo=timezone.utc)

    candidates = rider_races.get(zwift_id) or []
    if not candidates:
        return None

    # Allow small positive tolerance for timestamp skew between race docs and request writes.
    tolerance = timedelta(hours=6)
    best_race_id: str | None = None
    best_dt: datetime | None = None
    for race_id, race_dt in candidates:
        if not race_dt:
            continue
        normalized_race_dt = race_dt if race_dt.tzinfo else race_dt.replace(tzinfo=timezone.utc)
        if normalized_race_dt <= requested_dt + tolerance and (best_dt is None or normalized_race_dt > best_dt):
            best_dt = normalized_race_dt
            best_race_id = race_id
    return best_race_id


def _request_sort_key(req: dict[str, Any]) -> datetime:
    for key in ("reviewedAt", "submittedAt", "requestedAt"):
        dt = _parse_race_datetime(req.get(key))
        if dt:
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return datetime.min.replace(tzinfo=timezone.utc)


def _build_race_weight_verifications(race_id: str) -> list[dict[str, Any]]:
    rider_races = _collect_finish_race_map()
    by_zwift_id: dict[str, dict[str, Any]] = {}
    valid_days = load_weight_verification_valid_days(db)

    race_doc = db.collection('races').document(str(race_id)).get()
    race_data = race_doc.to_dict() if race_doc.exists else {}
    race_date = parse_calendar_date((race_data or {}).get('date')) or parse_calendar_date(
        (race_data or {}).get('resultsUpdatedAt')
    )
    finisher_ids = _collect_finisher_ids_from_results((race_data or {}).get('results'))

    for user_doc in db.collection('users').stream():
        user_data = user_doc.to_dict() or {}
        zwift_id = str(user_data.get('zwiftId') or user_doc.id or '').strip()
        if not zwift_id:
            continue
        verification = user_data.get('verification')
        verification = verification if isinstance(verification, dict) else {}

        requests = _pick_weight_requests(user_data)
        if not requests:
            continue

        mapped: list[dict[str, Any]] = []
        for req in requests:
            explicit_race_id = str(req.get('raceId') or '').strip() or None
            matched_race_id = explicit_race_id or _infer_request_race_id(
                zwift_id=zwift_id,
                requested_at=req.get('requestedAt'),
                rider_races=rider_races,
            )
            mapped.append({
                'userId': str(user_doc.id or ''),
                'zwiftId': zwift_id,
                'name': str(user_data.get('name') or ''),
                'status': str(req.get('status') or verification.get('status') or 'none'),
                'requestId': str(req.get('requestId') or ''),
                'requestedAt': req.get('requestedAt'),
                'submittedAt': req.get('submittedAt'),
                'reviewedAt': req.get('reviewedAt'),
                'deadline': req.get('deadline'),
                'rejectionReason': req.get('rejectionReason'),
                'raceId': matched_race_id,
                'raceName': str(req.get('raceName') or ''),
                'matchSource': 'explicit' if explicit_race_id else 'inferred',
                'source': str(req.get('source') or 'sampled'),
                'weighInDate': req.get('weighInDate'),
            })

        chosen = choose_weight_verification_for_race(
            mapped,
            race_id=str(race_id),
            race_date=race_date,
            is_finisher=zwift_id in finisher_ids,
            valid_days=valid_days,
            sort_key=_request_sort_key,
        )
        if chosen:
            by_zwift_id[zwift_id] = chosen

    return sorted(
        by_zwift_id.values(),
        key=lambda item: _request_sort_key(item),
        reverse=True,
    )


def _collect_finisher_ids_from_results(
    results: dict[str, Any] | None,
    allowed_categories: set[str] | None = None,
) -> set[str]:
    """Collect finisher zwiftIds from race results.

    When ``allowed_categories`` is provided, only result buckets whose key is in
    that set are considered. An empty set yields no finishers.
    """
    finishers: set[str] = set()
    if not isinstance(results, dict):
        return finishers

    for category, riders in results.items():
        if allowed_categories is not None and str(category) not in allowed_categories:
            continue
        if not isinstance(riders, list):
            continue
        for rider in riders:
            if not isinstance(rider, dict):
                continue
            zid = str(rider.get('zwiftId') or '').strip()
            finish_time = int(rider.get('finishTime') or 0)
            if zid and finish_time > 0:
                finishers.add(zid)
    return finishers


def _load_verification_categories() -> set[str]:
    if not db:
        return set()
    try:
        settings_doc = db.collection('league').document('settings').get()
        settings = settings_doc.to_dict() if settings_doc.exists else {}
    except Exception:
        settings = {}
    return verification_category_names((settings or {}).get('ligaCategories'))


def _resolve_target_race(
    race_id: str | None,
    allowed_categories: set[str],
) -> tuple[str | None, dict[str, Any], set[str]]:
    if not db:
        return None, {}, set()

    if race_id:
        race_doc = db.collection('races').document(str(race_id)).get()
        if not race_doc.exists:
            return None, {}, set()
        race_data = race_doc.to_dict() or {}
        finishers = _collect_finisher_ids_from_results(
            race_data.get('results'),
            allowed_categories,
        )
        return race_doc.id, race_data, finishers

    now_utc = datetime.now(timezone.utc)
    best_id = None
    best_data: dict[str, Any] = {}
    best_finishers: set[str] = set()
    best_dt: datetime | None = None

    for race_doc in db.collection('races').stream():
        race_data = race_doc.to_dict() or {}
        finishers = _collect_finisher_ids_from_results(
            race_data.get('results'),
            allowed_categories,
        )
        if not finishers:
            continue
        race_dt = _parse_race_datetime(race_data.get('date')) or _parse_race_datetime(race_data.get('resultsUpdatedAt'))
        if race_dt and race_dt > now_utc + timedelta(hours=6):
            continue
        if not best_id:
            best_id = race_doc.id
            best_data = race_data
            best_finishers = finishers
            best_dt = race_dt
            continue
        if best_dt is None and race_dt is None:
            continue
        if best_dt is None and race_dt is not None:
            best_id = race_doc.id
            best_data = race_data
            best_finishers = finishers
            best_dt = race_dt
            continue
        if best_dt is not None and race_dt is not None and race_dt > best_dt:
            best_id = race_doc.id
            best_data = race_data
            best_finishers = finishers
            best_dt = race_dt

    return best_id, best_data, best_finishers


def _extract_weight_kg_from_row(row: Any) -> float | None:
    if not isinstance(row, dict):
        return None
    for key in ("weightKg", "weight", "profileWeight", "zwiftWeight"):
        raw = row.get(key)
        if raw is None:
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        # Heuristic: values above ~1000 are likely grams.
        if val > 1000:
            val = val / 1000.0
        if val > 0:
            return round(val, 1)
    return None


def _extract_weight_kg_from_user(user_dict: dict[str, Any]) -> float | None:
    profile = user_dict.get("zwiftProfile") if isinstance(user_dict, dict) else {}
    if not isinstance(profile, dict):
        return None
    # Prefer top-level profile weight from Zwift; fall back to competition snapshot.
    raw = profile.get("weight")
    if raw is None:
        raw = profile.get("weightInGrams")
    if raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val > 1000:
        val = val / 1000.0
    return round(val, 1) if val > 0 else None


# Pending, approved, and rejected lists all show a race weight. Scanning every
# race document once per rider made each approve/reject wait on a full reload.
_RACE_WEIGHT_INDEX_TTL_S = 120.0
_FINISHER_USER_FIELDS = ["zwiftId", "registration", "verification"]
_race_weight_index_lock = threading.Lock()
_race_weight_index_cache: tuple[float, dict[str, tuple[float | None, str | None, str | None]]] | None = None


def clear_race_weight_index_cache() -> None:
    global _race_weight_index_cache
    with _race_weight_index_lock:
        _race_weight_index_cache = None


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _build_latest_race_weight_index() -> dict[str, tuple[float | None, str | None, str | None]]:
    """Latest race-result weight per zwiftId, from one pass over races."""
    best_weight: dict[str, float | None] = {}
    best_name: dict[str, str | None] = {}
    best_date: dict[str, str | None] = {}
    best_ts: dict[str, float] = {}
    if not db:
        return {}

    started = time.perf_counter()
    for race_doc in db.collection("races").stream():
        race = race_doc.to_dict() or {}
        race_date_raw = str(race.get("date") or "")
        race_dt = _parse_race_datetime(race.get("date")) or _parse_race_datetime(race.get("resultsUpdatedAt"))
        race_ts = race_dt.timestamp() if race_dt else float("-inf")
        race_name = str(race.get("name") or "")
        date_raw = race_date_raw or (race_dt.isoformat() if race_dt else None)
        results = race.get("results") or {}
        if not isinstance(results, dict):
            continue
        for riders in results.values():
            if not isinstance(riders, list):
                continue
            seen_in_category: set[str] = set()
            for row in riders:
                if not isinstance(row, dict):
                    continue
                zid = str(row.get("zwiftId") or "").strip()
                if not zid or zid in seen_in_category:
                    continue
                seen_in_category.add(zid)
                weight = _extract_weight_kg_from_row(row)
                prev_ts = best_ts.get(zid, float("-inf"))
                has_prev = zid in best_ts
                prev_weight = best_weight.get(zid) if has_prev else None
                # Latest row that actually has a weight. A later result with no
                # weight must not hide an earlier one, regardless of stream order.
                if weight is not None and (not has_prev or prev_weight is None or race_ts >= prev_ts):
                    best_weight[zid] = weight
                    best_name[zid] = race_name
                    best_date[zid] = date_raw
                    best_ts[zid] = race_ts
                elif weight is None and (not has_prev or (prev_weight is None and race_ts > prev_ts)):
                    best_weight[zid] = None
                    best_name[zid] = race_name
                    best_date[zid] = date_raw
                    best_ts[zid] = race_ts

    index = {
        zid: (best_weight[zid], best_name[zid], best_date[zid])
        for zid in best_ts
    }
    logger.info(
        "Built race weight index for %s riders in %.1fs",
        len(index),
        time.perf_counter() - started,
    )
    return index


def _latest_race_weight_index() -> dict[str, tuple[float | None, str | None, str | None]]:
    global _race_weight_index_cache
    now = time.monotonic()
    with _race_weight_index_lock:
        cached = _race_weight_index_cache
        if cached is not None and now - cached[0] < _RACE_WEIGHT_INDEX_TTL_S:
            return cached[1]
        index = _build_latest_race_weight_index()
        _race_weight_index_cache = (time.monotonic(), index)
        return index


def _resolve_latest_race_weight_for_rider(zwift_id: str, user_dict: dict[str, Any]) -> tuple[float | None, str | None, str | None]:
    profile_weight = _extract_weight_kg_from_user(user_dict)
    target_id = str(zwift_id or "").strip()
    if not target_id or not db:
        return profile_weight, None, None

    weight, name, date_raw = _latest_race_weight_index().get(target_id, (None, None, None))
    if weight is None:
        weight = profile_weight
    return weight, name, date_raw


def _remember_finisher_user(found: dict[str, User], covered: set[str], user: User) -> None:
    if not user.id:
        return
    found[str(user.id)] = user
    covered.add(str(user.id))
    zid = str(user.zwift_id or "").strip()
    if zid:
        covered.add(zid)


def _load_users_for_finisher_ids(finisher_ids: set[str]) -> list[User]:
    """Load only the finishers being sampled, not every registered user."""
    ids = [str(i).strip() for i in finisher_ids if str(i).strip()]
    if not ids or not db:
        return []

    found: dict[str, User] = {}
    covered: set[str] = set()
    for chunk in _chunks(ids, 100):
        refs = [db.collection("users").document(i) for i in chunk]
        snaps = db.get_all(refs, field_paths=_FINISHER_USER_FIELDS)
        for snap in snaps:
            if getattr(snap, "exists", False):
                _remember_finisher_user(found, covered, User(doc_snapshot=snap))

    missing = [i for i in ids if i not in covered]
    for chunk in _chunks(missing, 30):
        query = db.collection("users").where("zwiftId", "in", chunk).select(_FINISHER_USER_FIELDS)
        for snap in query.stream():
            _remember_finisher_user(found, covered, User(doc_snapshot=snap))
    return list(found.values())

@verification_bp.route('/admin/verification/trigger', methods=['POST'])
def trigger_verification():
    """
    Admin endpoint to randomly select a percentage of riders for weight verification.
    Body: { "percentage": 5, "deadlineDays": 7, "raceId": "optional-race-id" }
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    try:
        body, err = parse_body(TriggerVerificationRequest, request.get_json(silent=True) or {})
        if err:
            return err
        percentage = body.percentage
        deadline_days = body.deadlineDays
        requested_race_id = body.raceId

        verification_cats = _load_verification_categories()
        if not verification_cats:
            return jsonify({
                'message': (
                    'No categories are marked for verification in league settings '
                    '(ligaCategories.requiresVerification).'
                ),
                'selectedCount': 0,
                'totalEligible': 0,
                'verificationCategories': [],
            }), 400

        target_race_id, target_race, finisher_ids = _resolve_target_race(
            requested_race_id,
            verification_cats,
        )
        if not target_race_id:
            return jsonify({
                'message': 'No finished race with results found.',
                'selectedCount': 0,
                'totalEligible': 0,
                'verificationCategories': sorted(verification_cats),
            }), 400
        if not finisher_ids:
            return jsonify({
                'message': (
                    f'Race {target_race_id} has no finishers in verification categories '
                    f'({", ".join(sorted(verification_cats))}).'
                ),
                'selectedCount': 0,
                'totalEligible': 0,
                'raceId': target_race_id,
                'verificationCategories': sorted(verification_cats),
            }), 400

        # 1. Eligible finishers from the selected race (registered, not already pending/submitted)
        all_users = _load_users_for_finisher_ids(finisher_ids)
        
        valid_days = load_weight_verification_valid_days(db)
        today = copenhagen_today()
        eligible_riders = []
        for user in all_users:
            if not user.is_registered:
                continue
            user_id = str(user.id or '').strip()
            user_zwift_id = str(user.zwift_id or '').strip()
            if user_id not in finisher_ids and user_zwift_id not in finisher_ids:
                continue

            weight_requests = _pick_weight_requests(user.to_dict() if hasattr(user, 'to_dict') else {})
            if should_skip_weight_sampling(
                user.verification_status,
                weight_requests,
                as_of=today,
                valid_days=valid_days,
            ):
                continue
            eligible_riders.append(user.id)

        if not eligible_riders:
            race_name = target_race.get('name') or target_race_id
            return jsonify({
                'message': f'No eligible finishers found for race "{race_name}".',
                'selectedCount': 0,
                'totalEligible': 0,
                'raceId': target_race_id,
                'raceName': target_race.get('name', ''),
                'totalFinishers': len(finisher_ids),
            }), 200

        # 2. Select Random Sample
        count_to_select = max(1, int(len(eligible_riders) * (percentage / 100)))
        selected_ids = random.sample(eligible_riders, min(len(eligible_riders), count_to_select))

        # 3. Update User Docs
        deadline = datetime.now(timezone.utc) + timedelta(days=deadline_days)
        batch = db.batch()
        
        updated_count = 0
        now = datetime.now(timezone.utc).isoformat()
        
        for uid in selected_ids:
            doc_ref = db.collection('users').document(uid)
            
            # Create new request object
            request_id = str(uuid.uuid4())
            new_request = {
                'requestId': request_id,
                'requestedAt': now,
                'type': 'weight',
                'status': 'pending',
                'source': 'sampled',
                'deadline': deadline,
                'raceId': target_race_id,
                'raceName': str(target_race.get('name') or ''),
            }
            
            updates = {
                'verification.status': 'pending',
                'verification.currentRequest': new_request,
                'verification.history': firestore.ArrayUnion([new_request]),
            }
            batch.update(doc_ref, updates)
            updated_count += 1
            
            # Commit batch every 400 updates (limit is 500)
            if updated_count % 400 == 0:
                batch.commit()
                batch = db.batch()

        if updated_count % 400 != 0:
            batch.commit()

        return jsonify({
            'message': f'Triggered verification for {len(selected_ids)} riders.',
            'selectedCount': len(selected_ids),
            'totalEligible': len(eligible_riders),
            'raceId': target_race_id,
            'raceName': target_race.get('name', ''),
            'totalFinishers': len(finisher_ids),
            'verificationCategories': sorted(verification_cats),
        }), 200

    except Exception as e:
        return jsonify({'message': str(e)}), 500


@verification_bp.route('/verification/submit', methods=['POST'])
def submit_verification():
    """
    User endpoint to submit a video link.
    Body: { "videoLink": "https://..." }
    """
    try:
        auth_header = request.headers.get('Authorization')
        if not auth_header or not auth_header.startswith('Bearer '):
            return jsonify({'message': 'Unauthorized'}), 401
        id_token = auth_header.split('Bearer ')[1]
        decoded = auth.verify_id_token(id_token)
        uid = decoded['uid']
    except Exception as e:
        return jsonify({'message': 'Unauthorized'}), 401

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    try:
        body, err = parse_body(SubmitVerificationRequest, request.get_json(silent=True) or {})
        if err:
            return err
        video_link = body.videoLink
        weigh_in_date = body.weighInDate

        # Resolve user
        user = UserService.get_user_by_auth_uid(uid)
        if not user:
             return jsonify({'message': 'User profile not found'}), 404

        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            new_status, current_req, updated_requests = prepare_weight_submit(
                status=user.verification_status,
                current_request=user.current_verification_request,
                history=user.verification_history,
                video_link=video_link,
                weigh_in_date=weigh_in_date,
                now_iso=now_iso,
                today=copenhagen_today(),
            )
        except WeightSubmitError as exc:
            return jsonify({'message': str(exc)}), 400

        user.update({
            'verification.status': new_status,
            'verification.currentRequest': current_req,
            'verification.history': updated_requests,
        })
        return jsonify({'message': 'Verification submitted successfully.'}), 200

    except Exception as e:
        return jsonify({'message': str(e)}), 500


@verification_bp.route('/admin/verification/review', methods=['POST'])
def review_verification():
    """
    Admin endpoint to approve/reject a submission.
    Also supports amending a previous approved/rejected decision.
    Body: { "userId": "...", "action": "approve" | "reject", "reason": "..." }
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500
        
    try:
        body, err = parse_body(ReviewVerificationRequest, request.get_json(silent=True) or {})
        if err:
            return err
        target_user_id = body.userId
        action = body.action
        reason = body.reason
        weigh_in_override = body.weighInDate
        if weigh_in_override:
            parsed_override = parse_weigh_in_date(weigh_in_override)
            if not parsed_override:
                return jsonify({'message': 'weighInDate must be YYYY-MM-DD'}), 400
            if parsed_override > copenhagen_today():
                return jsonify({'message': 'Weigh-in date cannot be in the future.'}), 400

        user = UserService.get_user_by_id(target_user_id)
        if not user:
            return jsonify({'message': 'User not found'}), 404
            
        requests = user.verification_history
        
        # Find the reviewable request (submitted, approved, or rejected)
        updated_requests = []
        found = False
        reviewer_id = "Admin"
        try:
            auth_header = request.headers.get('Authorization')
            if auth_header:
                id_token = auth_header.split('Bearer ')[1]
                decoded = auth.verify_id_token(id_token)
                admin_uid = decoded['uid']
                
                reviewer_id = "Admin"
                if admin_uid:
                     admin_user = UserService.get_user_by_auth_uid(admin_uid)
                     if admin_user:
                         reviewer_id = admin_user.name or 'Admin'

        except Exception as e:
            logger.error(f"Could not resolve admin name: {e}")
            pass
        
        new_status = 'approved' if action == 'approve' else 'rejected'

        now_iso = datetime.now(timezone.utc).isoformat()
        current_req = user.current_verification_request if isinstance(user.current_verification_request, dict) else {}
        reviewable_statuses = {'submitted', 'approved', 'rejected'}

        target_request_id = str(current_req.get('requestId') or '').strip()
        if target_request_id:
            for req in reversed(requests):
                if req.get('type') != 'weight':
                    continue
                if str(req.get('requestId') or '').strip() == target_request_id:
                    found = True
                    break

        if not found:
            for req in reversed(requests):
                if req.get('type') == 'weight' and req.get('status') in reviewable_statuses:
                    target_request_id = str(req.get('requestId') or '').strip()
                    found = True
                    break

        if not found and current_req.get('type') == 'weight' and current_req.get('status') in reviewable_statuses:
            found = True
            target_request_id = str(current_req.get('requestId') or '').strip()

        if not found:
            return jsonify({'message': 'No reviewable verification found to update.'}), 400

        if current_req.get('type') == 'weight' and (
            (target_request_id and str(current_req.get('requestId') or '').strip() == target_request_id)
            or (not target_request_id and current_req.get('status') in reviewable_statuses)
        ):
            current_req['status'] = new_status
            current_req['reviewedAt'] = now_iso
            current_req['reviewerId'] = reviewer_id
            apply_review_weigh_in_date(current_req, weigh_in_override)
            if action == 'reject':
                current_req['rejectionReason'] = reason
            else:
                current_req.pop('rejectionReason', None)

        for req in requests:
            matches_target = False
            if req.get('type') == 'weight':
                if target_request_id and str(req.get('requestId') or '').strip() == target_request_id:
                    matches_target = True
                elif not target_request_id and req.get('status') in reviewable_statuses:
                    matches_target = True

            if matches_target:
                req['status'] = new_status
                req['reviewedAt'] = now_iso
                req['reviewerId'] = reviewer_id
                apply_review_weigh_in_date(req, weigh_in_override)
                if action == 'reject':
                    req['rejectionReason'] = reason
                else:
                    req.pop('rejectionReason', None)
                # Only update the first matching history item when requestId is absent.
                if not target_request_id:
                    target_request_id = str(req.get('requestId') or '__updated_once__')
            updated_requests.append(req)
            
        user.update({
            'verification.status': new_status,
            'verification.history': updated_requests,
            'verification.currentRequest': current_req
        })

        
        return jsonify({'message': f'Verification {new_status}.'}), 200

    except Exception as e:
        return jsonify({'message': str(e)}), 500

@verification_bp.route('/admin/verification/pending', methods=['GET'])
def get_pending_verifications():
    """
    Get list of users with 'submitted' status.
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500
        
    try:
        users = UserService.get_pending_verifications()
        
        pending = []
        for user in users:
            user_dict = user.to_dict() if hasattr(user, "to_dict") else {}
            rider_zwift_id = str((user_dict or {}).get("zwiftId") or user.id or "").strip()
            last_weight_kg, last_race_name, last_race_date = _resolve_latest_race_weight_for_rider(
                rider_zwift_id,
                user_dict or {},
            )
            latest_profile_updated_at = ((user_dict or {}).get('zwiftProfile') or {}).get('updatedAt')

            # Find the submitted request details
            requests = user.verification_history
            current = user.current_verification_request
            
            # Prefer current request if it matches
            active_req = current if current.get('status') == 'submitted' else next((r for r in requests if r.get('status') == 'submitted'), {})
            
            pending.append({
                'id': user.id,
                'name': user.name,
                'email': str((user_dict or {}).get('email') or ''),
                'club': user.club,
                'videoLink': active_req.get('videoLink'),
                'submittedAt': active_req.get('submittedAt'),
                'weighInDate': active_req.get('weighInDate'),
                'source': str(active_req.get('source') or 'sampled'),
                'lastRaceWeightKg': last_weight_kg,
                'lastRaceName': last_race_name,
                'lastRaceDate': last_race_date,
                'latestProfileUpdatedAt': latest_profile_updated_at,
            })
            
        return jsonify({'pending': pending}), 200
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@verification_bp.route('/admin/verification/requests', methods=['GET'])
def get_active_requests():
    """
    Get list of users with 'pending' status (awaiting submission).
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500
        
    try:
        users = UserService.get_active_verification_requests()
        
        active = []
        for user in users:
            current = user.current_verification_request
            user_dict = user.to_dict() if hasattr(user, "to_dict") else {}
            
            active.append({
                'id': user.id,
                'name': user.name,
                'email': str((user_dict or {}).get('email') or ''),
                'club': user.club,
                'deadline': current.get('deadline'),
                'source': str(current.get('source') or 'sampled'),
                'weighInDate': current.get('weighInDate'),
            })
            
        return jsonify({'requests': active}), 200
    except Exception as e:
        return jsonify({'message': str(e)}), 500


@verification_bp.route('/admin/races/<race_id>/weight-verifications', methods=['GET'])
def get_race_weight_verifications(race_id: str):
    """
    Return race-scoped weight verification status for riders selected in/for this race.
    Matching order:
      1) verification request explicit raceId
      2) legacy fallback by latest finished race at requestedAt
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    try:
        race_doc = db.collection('races').document(str(race_id)).get()
        if not race_doc.exists:
            return jsonify({'message': 'Race not found'}), 404
        verifications = _build_race_weight_verifications(str(race_id))
        return jsonify({'verifications': verifications}), 200
    except Exception as e:
        return jsonify({'message': str(e)}), 500


@verification_bp.route('/races/<race_id>/weight-verifications', methods=['GET'])
def get_public_race_weight_verifications(race_id: str):
    """Return race-scoped weight verification statuses for signed-in users."""
    try:
        verify_user_token(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    try:
        race_doc = db.collection('races').document(str(race_id)).get()
        if not race_doc.exists:
            return jsonify({'message': 'Race not found'}), 404

        # Public view only needs status output, no admin metadata. Shared between servers:
        # building it reads every user and every race, and every visitor to a race asks for it.
        public_rows = shared_state.cached(
            db, f'weight-status:{race_id}', PUBLIC_WEIGHT_STATUS_TTL_SECONDS,
            lambda: [{
                'zwiftId': str(v.get('zwiftId') or ''),
                'status': str(v.get('status') or ''),
            } for v in _build_race_weight_verifications(str(race_id))
                if str(v.get('zwiftId') or '').strip()],
        )
        return jsonify({'verifications': public_rows}), 200
    except Exception as e:
        return jsonify({'message': str(e)}), 500

@verification_bp.route('/admin/verification/revoke/<user_id>', methods=['POST'])
def revoke_verification(user_id):
    """
    Admin endpoint to revoke a pending verification request for a specific user.
    Resets their verification status back to 'none' and clears the current request.
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    try:
        user = UserService.get_user_by_id(user_id)
        if not user:
            return jsonify({'message': 'User not found'}), 404

        if user.verification_status != 'pending':
            return jsonify({'message': 'User does not have a pending verification request'}), 400

        # Mark the current request as revoked in history
        requests = user.verification_history
        now_iso = datetime.now(timezone.utc).isoformat()
        updated_requests = []
        for req in requests:
            if req.get('status') == 'pending' and req.get('type') == 'weight':
                req['status'] = 'revoked'
                req['revokedAt'] = now_iso
            updated_requests.append(req)

        user.update({
            'verification.status': 'none',
            'verification.currentRequest': {},
            'verification.history': updated_requests
        })

        return jsonify({'message': 'Verification request revoked.'}), 200

    except Exception as e:
        return jsonify({'message': str(e)}), 500


@verification_bp.route('/admin/verification/approved', methods=['GET'])
def get_approved_verifications():
    """
    Get list of users with 'approved' status.
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500
        
    try:
        users = UserService.get_approved_verifications(limit=50)
        
        approved = []
        for user in users:
            requests = user.verification_history
            current = user.current_verification_request
            user_dict = user.to_dict() if hasattr(user, "to_dict") else {}
            rider_zwift_id = str((user_dict or {}).get("zwiftId") or user.id or "").strip()
            last_weight_kg, last_race_name, last_race_date = _resolve_latest_race_weight_for_rider(
                rider_zwift_id,
                user_dict or {},
            )
            latest_profile_updated_at = ((user_dict or {}).get('zwiftProfile') or {}).get('updatedAt')
            
            # Find the approved request (most recent one preferably)
            approved_req = current if current.get('status') == 'approved' else next((r for r in reversed(requests) if r.get('status') == 'approved'), {})
            
            approved.append({
                'id': user.id,
                'name': user.name,
                'club': user.club,
                'approvedAt': approved_req.get('reviewedAt'),
                'approvedBy': approved_req.get('reviewerId', 'Admin'),
                'videoLink': approved_req.get('videoLink'),
                'weighInDate': approved_req.get('weighInDate'),
                'source': str(approved_req.get('source') or 'sampled'),
                'lastRaceWeightKg': last_weight_kg,
                'lastRaceName': last_race_name,
                'lastRaceDate': last_race_date,
                'latestProfileUpdatedAt': latest_profile_updated_at,
            })
            
        return jsonify({'approved': approved}), 200
    except Exception as e:
        return jsonify({'message': str(e)}), 500


@verification_bp.route('/admin/verification/rejected', methods=['GET'])
def get_rejected_verifications():
    """
    Get list of users with 'rejected' status.
    """
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    try:
        users = UserService.get_rejected_verifications(limit=50)

        rejected = []
        for user in users:
            requests = user.verification_history
            current = user.current_verification_request
            user_dict = user.to_dict() if hasattr(user, "to_dict") else {}
            rider_zwift_id = str((user_dict or {}).get("zwiftId") or user.id or "").strip()
            last_weight_kg, last_race_name, last_race_date = _resolve_latest_race_weight_for_rider(
                rider_zwift_id,
                user_dict or {},
            )
            latest_profile_updated_at = ((user_dict or {}).get('zwiftProfile') or {}).get('updatedAt')

            rejected_req = current if current.get('status') == 'rejected' else next((r for r in reversed(requests) if r.get('status') == 'rejected'), {})

            rejected.append({
                'id': user.id,
                'name': user.name,
                'club': user.club,
                'rejectedAt': rejected_req.get('reviewedAt'),
                'rejectedBy': rejected_req.get('reviewerId', 'Admin'),
                'rejectionReason': rejected_req.get('rejectionReason', ''),
                'videoLink': rejected_req.get('videoLink'),
                'weighInDate': rejected_req.get('weighInDate'),
                'source': str(rejected_req.get('source') or 'sampled'),
                'lastRaceWeightKg': last_weight_kg,
                'lastRaceName': last_race_name,
                'lastRaceDate': last_race_date,
                'latestProfileUpdatedAt': latest_profile_updated_at,
            })

        return jsonify({'rejected': rejected}), 200
    except Exception as e:
        return jsonify({'message': str(e)}), 500


@verification_bp.route('/admin/verification/weight-valid-days', methods=['POST'])
def set_weight_valid_days():
    try:
        require_admin(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    body, err = parse_body(WeightValidDaysRequest, request.get_json(silent=True) or {})
    if err:
        return err

    db.collection('league').document('settings').set(
        {'weightVerificationValidDays': body.days},
        merge=True,
    )
    return jsonify({'ok': True, 'weightVerificationValidDays': body.days}), 200
