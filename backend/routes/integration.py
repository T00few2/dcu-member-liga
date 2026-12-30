import datetime
import logging
import re
import threading

from flask import Blueprint, jsonify, request, redirect
from firebase_admin import firestore
from extensions import db, strava_service, get_zwift_game_service, get_zwift_service, get_zwift_insider_service
from config import FRONTEND_URL
from authz import verify_user_token, AuthzError
from services.club_kits import extract_game_client_fields, extract_level_fields
from services.division_agent import queue as division_queue
from services.leadin_elevation import leadin_elevation
from services.route_segment_spline import segment_spline_positions
from services.sauce_elevation import route_elevation, route_leadin_profile
from services.sauce_profile_segments import measured_profile_segments
from services.zwift_drop_levels import ensure_drop_level_fields
from services.schema_validation import with_schema_version
from services.participant_rows import activity_count_in_range
from services.zwift_tokens import (
    delete_token_doc,
    get_token_doc,
    get_valid_access_token,
    resolve_canonical_user_doc_id,
    resolve_user_doc_id_from_auth_uid,
    save_token_doc,
    upsert_from_token_response,
)
from services.weight_history import append_weight_history_entry
from services import zwift_signin
from utils.rate_limit import allow, client_ip
import secrets
import requests
from bs4 import BeautifulSoup
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

integration_bp = Blueprint('integration', __name__)


def _competition_metrics_to_profile(
    competition: dict,
    profile: dict,
    existing_zwift_profile: dict | None = None,
) -> dict:
    """Map competitionMetrics + profile fields to the zwiftProfile Firestore shape."""
    mapped = {
        'ftp': competition.get('ftp') or competition.get('zftp'),
        'zftp': competition.get('zftp'),
        'zmap': competition.get('zmap'),
        'racingScore': competition.get('racingScore'),
        'powerCompoundScore': competition.get('powerCompoundScore'),
        'vo2max': competition.get('vo2max'),
        'category': competition.get('category'),
        'categoryWomen': competition.get('categoryWomen'),
        'weightInGrams': competition.get('weightInGrams'),
        'weight': profile.get('weight'),
        'height': profile.get('heightInMillimeters'),
        'powerSourceType': profile.get('powerSourceType'),
        'powerSourceModel': profile.get('powerSourceModel'),
        'imageSrc': profile.get('imageSrc') or None,
        'updatedAt': firestore.SERVER_TIMESTAMP,
    }
    if isinstance(profile.get('male'), bool):
        mapped['male'] = profile['male']
    elif isinstance(existing_zwift_profile, dict) and isinstance(existing_zwift_profile.get('male'), bool):
        mapped['male'] = existing_zwift_profile['male']
    levels = extract_level_fields(profile)
    if levels.get('dropLevel') is not None:
        mapped.update(levels)
    elif isinstance(existing_zwift_profile, dict):
        for key in ('achievementLevel', 'dropLevel', 'totalExperiencePoints'):
            if existing_zwift_profile.get(key) is not None:
                mapped[key] = existing_zwift_profile[key]
    client = extract_game_client_fields(profile)
    if client:
        mapped.update(client)
    elif isinstance(existing_zwift_profile, dict):
        for key in ('gameClientUserAgent', 'gameClientPlatform', 'canEnterUnlockCode'):
            if existing_zwift_profile.get(key) is not None:
                mapped[key] = existing_zwift_profile[key]
    return mapped


_activity_count_in_range = activity_count_in_range


def _power_profile_to_firestore(power_profile: dict) -> dict:
    """Map /api/link/power-curve/power-profile response to the zwiftPowerCurve Firestore shape."""
    return {
        'zftp': power_profile.get('zftp'),
        'zmap': power_profile.get('zmap'),
        'vo2max': power_profile.get('vo2max'),
        'category': power_profile.get('category'),
        'categoryWomen': power_profile.get('categoryWomen'),
        'validPowerProfile': power_profile.get('validPowerProfile'),
        'metricsTimestamp': power_profile.get('metricsTimestamp'),
        'cpBestEfforts': power_profile.get('cpBestEfforts'),
        'relevantCpEfforts': power_profile.get('relevantCpEfforts'),
        'activityCountInRange': _activity_count_in_range(power_profile),
        'updatedAt': firestore.SERVER_TIMESTAMP,
    }


def _resolve_user_doc_ref_from_uid(uid: str):
    user_doc_id = resolve_user_doc_id_from_auth_uid(uid)
    if not user_doc_id:
        return None
    return db.collection('users').document(str(user_doc_id))


# --- ACCOUNT LINKING (shared by Strava and Zwift) ---
#
# The callback links nothing. It hands the one-time code to the browser that approved, and the
# app posts it to /<provider>/confirm with the logged-in rider's token. The link is only made
# when that rider is the one who started it, so a link sent to somebody else never attaches
# their account to the sender's profile.

OAUTH_STATE_MAX_AGE_SECONDS = 600


def _oauth_state_expired(state_data: dict) -> bool:
    created_at = state_data.get('createdAt')
    if not created_at:
        return False
    age = datetime.datetime.now(datetime.timezone.utc) - created_at
    return age.total_seconds() > OAUTH_STATE_MAX_AGE_SECONDS


def _redirect_to_confirm(provider: str, state: str, code: str):
    query = urlencode({provider: 'confirm', 'state': state, 'code': code})
    return redirect(f"{FRONTEND_URL}/register?{query}")


def _redirect_link_failed(provider: str, status: str):
    """The rider's own browser is here: send it back to the app, which explains the status."""
    return redirect(f"{FRONTEND_URL}/register?{urlencode({provider: status})}")


def _confirm_link(states_collection: str, link):
    """Check the logged-in rider against the state, spend the state, then run `link(uid, code)`.

    `link` returns False when the provider rejects the code.
    """
    try:
        decoded = verify_user_token(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    body = request.get_json(silent=True) or {}
    state, code = str(body.get('state') or ''), str(body.get('code') or '')
    if not state or not code or '/' in state:
        return jsonify({'status': 'error', 'message': 'Missing code or state'}), 400

    state_ref = db.collection(states_collection).document(state)
    state_doc = state_ref.get()
    if not state_doc.exists:
        return jsonify({'status': 'expired'}), 410
    state_data = state_doc.to_dict() or {}
    state_ref.delete()  # one attempt only, whoever makes it

    uid = decoded['uid']
    if state_data.get('uid') != uid:
        logger.warning("%s: confirm by a different user than the one who started the link", states_collection)
        return jsonify({'status': 'mismatch'}), 403
    if _oauth_state_expired(state_data):
        return jsonify({'status': 'expired'}), 410
    if not link(uid, code):
        return jsonify({'status': 'error'}), 502
    return jsonify({'status': 'connected'}), 200


# --- STRAVA ---

@integration_bp.route('/strava/login', methods=['GET'])
def strava_login_get():
    return jsonify({'message': 'Use POST /strava/login with Authorization header'}), 405

@integration_bp.route('/strava/login', methods=['POST'])
def strava_login_post():
    try:
        decoded = verify_user_token(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code
    uid = decoded['uid']

    body = request.get_json(silent=True) or {}
    zwift_id = body.get('zwiftId')

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    state = secrets.token_urlsafe(32)
    db.collection('strava_oauth_states').document(state).set({
        'uid': uid,
        'zwiftId': zwift_id,
        'createdAt': firestore.SERVER_TIMESTAMP
    })

    url = strava_service.build_authorize_url(state)
    return jsonify({'url': url}), 200

@integration_bp.route('/strava/callback', methods=['GET'])
def strava_callback():
    code = request.args.get('code')
    state = request.args.get('state')
    error = request.args.get('error')
    
    if error:
        return _redirect_link_failed('strava', 'cancelled' if error == 'access_denied' else 'error')
    if not code or not state:
        return _redirect_link_failed('strava', 'error')

    if not db: return jsonify({'error': 'DB not available'}), 500

    state_ref = db.collection('strava_oauth_states').document(state)
    state_doc = state_ref.get()
    if not state_doc.exists:
        return _redirect_link_failed('strava', 'expired')
    if _oauth_state_expired(state_doc.to_dict() or {}):
        state_ref.delete()
        return _redirect_link_failed('strava', 'expired')

    return _redirect_to_confirm('strava', state, code)


@integration_bp.route('/strava/confirm', methods=['POST'])
def strava_confirm():
    """Finish linking Strava for the logged-in rider who started it."""
    return _confirm_link('strava_oauth_states', _link_strava)


def _link_strava(uid: str, code: str) -> bool:
    # Resolve the canonical user document the same way Zwift OAuth does:
    # auth_mappings → authUid query → fallback to uid.
    # This ensures tokens land at strava_tokens/{zwiftDocId}, not strava_tokens/{authUid}.
    user_doc_ref = _resolve_user_doc_ref_from_uid(uid)
    if not user_doc_ref:
        user_doc_ref = db.collection('users').document(uid)

    status_code, token_data = strava_service.exchange_code_for_tokens(code)
    if status_code != 200:
        logger.warning("Strava token exchange failed with status %s", status_code)
        return False

    # Store tokens in the dedicated collection, keyed by the user doc ID
    token_ref = db.collection('strava_tokens').document(user_doc_ref.id)
    token_ref.set({
        'athlete_id': token_data.get('athlete', {}).get('id'),
        'access_token': token_data.get('access_token'),
        'refresh_token': token_data.get('refresh_token'),
        'expires_at': token_data.get('expires_at'),
    }, merge=True)

    # Record that Strava is connected in the user doc (no tokens here)
    user_doc_ref.set(with_schema_version({
        'connections': {'strava': {'athlete_id': token_data.get('athlete', {}).get('id')}},
        'updatedAt': firestore.SERVER_TIMESTAMP,
    }), merge=True)
    # New power data: the division agent reviews the rider again (riders without a
    # trusted vELO only; the worker skips everyone else).
    division_queue.safe_enqueue(db, str(user_doc_ref.id), "strava_connected")
    return True


@integration_bp.route('/strava/deauthorize', methods=['POST'])
def strava_deauthorize():
    try:
        decoded = verify_user_token(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code
    uid = decoded['uid']

    if not db: return jsonify({'error': 'DB not available'}), 500

    user_doc_ref = _resolve_user_doc_ref_from_uid(uid)
    if not user_doc_ref:
        user_doc_ref = db.collection('users').document(uid)

    access_token = None
    user_doc = user_doc_ref.get()
    if user_doc.exists:
        user_data = user_doc.to_dict() or {}
        access_token = (user_data.get('connections') or {}).get('strava', {}).get('access_token')

    # Check strava_tokens — try the resolved doc ID (zwiftId) first, then the
    # raw auth UID as a fallback for tokens stored under the old scheme.
    if not access_token:
        for candidate in dict.fromkeys([user_doc_ref.id, uid]):  # deduplicated, order preserved
            try:
                token_doc = db.collection('strava_tokens').document(candidate).get()
                if token_doc.exists:
                    access_token = (token_doc.to_dict() or {}).get('access_token')
                    break
            except Exception as e:
                logger.warning(f"Failed to fetch Strava tokens doc {candidate}: {e}")

    revoked = strava_service.deauthorize(access_token) if access_token else False

    # Delete from both possible locations so we don't leave orphaned token docs.
    for candidate in dict.fromkeys([user_doc_ref.id, uid]):
        try:
            db.collection('strava_tokens').document(candidate).delete()
        except Exception as e:
            logger.warning(f"Failed to delete Strava tokens doc {candidate}: {e}")

    try:
        user_doc_ref.update({
            'connections.strava': firestore.DELETE_FIELD,
        })
    except Exception as e:
        logger.warning(f"Failed to clean up Strava fields from user doc: {e}")

    return jsonify({'message': 'Strava disconnected', 'revoked': revoked}), 200


# --- ZWIFT OAUTH ---

ZWIFT_SIGNIN_MODE = 'signin'


def _zwift_signin_redirect(**params):
    return redirect(f"{FRONTEND_URL}/auth/zwift?{urlencode(params)}")


@integration_bp.route('/zwift/login', methods=['GET'])
def zwift_login_get():
    return jsonify({'message': 'Use POST /zwift/login with Authorization header'}), 405


@integration_bp.route('/zwift/login', methods=['POST'])
def zwift_login_post():
    try:
        decoded = verify_user_token(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    uid = decoded['uid']
    body = request.get_json(silent=True) or {}
    state = secrets.token_urlsafe(32)
    prompt_login = bool(body.get('promptLogin', False))

    db.collection('zwift_oauth_states').document(state).set({
        'uid': uid,
        'createdAt': firestore.SERVER_TIMESTAMP,
    })

    zwift_service = get_zwift_service()
    url = zwift_service.build_authorize_url(state=state, prompt_login=prompt_login)
    return jsonify({'url': url}), 200


@integration_bp.route('/auth/zwift/start', methods=['POST'])
def zwift_signin_start():
    """Start "Log ind med Zwift" for a visitor who is not signed in."""
    if not allow(f"zwift-signin-start:{client_ip()}", limit=20, window_seconds=60):
        return jsonify({'message': 'Too many requests'}), 429
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    body = request.get_json(silent=True) or {}
    intent = body.get('intent') if body.get('intent') in ('login', 'register') else 'login'
    state = secrets.token_urlsafe(32)
    db.collection('zwift_oauth_states').document(state).set({
        'mode': ZWIFT_SIGNIN_MODE,
        'intent': intent,
        'createdAt': firestore.SERVER_TIMESTAMP,
    })
    url = get_zwift_service().build_authorize_url(state=state)
    return jsonify({'url': url}), 200


@integration_bp.route('/auth/zwift/exchange', methods=['POST'])
def zwift_signin_exchange():
    """Swap the one-time code from the callback redirect for a Firebase custom token."""
    if not allow(f"zwift-signin-exchange:{client_ip()}", limit=30, window_seconds=60):
        return jsonify({'message': 'Too many requests'}), 429
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    body = request.get_json(silent=True) or {}
    try:
        login = zwift_signin.consume_login_code(db, body.get('code'))
        custom_token = zwift_signin.mint_custom_token(login['uid'])
    except zwift_signin.ZwiftSigninError as exc:
        return jsonify({'message': 'Login-linket er udløbet eller allerede brugt. Prøv igen.', 'code': exc.code}), 400
    except Exception as exc:
        logger.error("Failed to mint Firebase custom token: %s", exc)
        return jsonify({'message': 'Login fejlede. Prøv igen.', 'code': 'token_error'}), 500
    return jsonify({'customToken': custom_token, 'intent': login.get('intent')}), 200


def _exchange_and_fetch_profile(zwift_service, code: str) -> tuple[dict, dict] | None:
    status_code, token_data = zwift_service.exchange_code_for_tokens(code)
    if status_code != 200:
        logger.warning("Zwift token exchange failed with status %s", status_code)
        return None
    profile = zwift_service.get_profile(
        user_access_token=token_data.get('access_token'),
        include_competition_metrics=True,
        include_achievements=True,
    ) or {}
    return token_data, profile


def _persist_zwift_connection(zwift_service, user_doc_ref, auth_uid: str, token_data: dict, profile: dict) -> None:
    """Store tokens, profile, power curve and webhook subscriptions for a connected rider."""
    access_token = token_data.get('access_token')
    competition = profile.get('competitionMetrics') or {}
    zwift_user_id = profile.get('userId')
    profile_numeric_id = profile.get('id')
    upsert_from_token_response(
        user_doc_ref.id,
        token_data,
        scopes=token_data.get('scope'),
        zwift_user_id=zwift_user_id,
    )

    power_profile = zwift_service.get_power_profile(access_token)
    existing_user = user_doc_ref.get().to_dict() or {}
    existing_zwift_profile = existing_user.get('zwiftProfile') if isinstance(existing_user.get('zwiftProfile'), dict) else {}
    zwift_profile = _competition_metrics_to_profile(
        competition, profile, existing_zwift_profile
    )
    zwift_profile = ensure_drop_level_fields(profile_numeric_id, zwift_profile)

    callback_update: dict = {
        'authUid': auth_uid,
        'zwiftUserId': zwift_user_id,
        'zwiftProfile': zwift_profile,
        'connections': {
            'zwift': {
                'connected': True,
                'connectedAt': firestore.SERVER_TIMESTAMP,
                'scope': token_data.get('scope'),
                'userId': zwift_user_id,
                'profileId': profile_numeric_id,
            }
        },
        'updatedAt': firestore.SERVER_TIMESTAMP,
    }
    if profile_numeric_id is not None:
        callback_update['zwiftId'] = str(profile_numeric_id)
    if power_profile:
        callback_update['zwiftPowerCurve'] = _power_profile_to_firestore(power_profile)

    user_doc_ref.set(with_schema_version(callback_update), merge=True)
    try:
        append_weight_history_entry(
            db=db,
            user_doc_id=user_doc_ref.id,
            profile_payload=profile,
            source="racing_profile",
            trigger="oauth_callback",
        )
    except Exception as exc:
        logger.warning("Failed to append weight history after OAuth callback for %s: %s", user_doc_ref.id, exc)

    try:
        zwift_service.subscribe_activity(access_token)
        zwift_service.subscribe_racing_score(access_token)
        zwift_service.subscribe_power_curve(access_token)
    except Exception as exc:
        logger.warning(f"Failed to subscribe to Zwift webhooks for {zwift_user_id}: {exc}")


def _complete_zwift_signin(zwift_service, token_data: dict, profile: dict, intent: str | None):
    try:
        account = zwift_signin.resolve_signin_account(db, profile)
    except zwift_signin.ZwiftSigninError as exc:
        logger.warning("Zwift sign-in failed: %s", exc)
        return _zwift_signin_redirect(error=exc.code)

    _persist_zwift_connection(zwift_service, account.user_doc_ref, account.uid, token_data, profile)

    mapping = {'lastLogin': firestore.SERVER_TIMESTAMP}
    # Only map to the Zwift ID when the rider's doc is keyed by it; a Google-era
    # draft doc keyed by uid is found via the authUid query instead.
    if account.user_doc_ref.id == account.zwift_id:
        mapping['zwiftId'] = account.zwift_id
    db.collection('auth_mappings').document(account.uid).set(mapping, merge=True)

    code = zwift_signin.create_login_code(db, account.uid, intent)
    return _zwift_signin_redirect(code=code)


@integration_bp.route('/zwift/callback', methods=['GET'])
def zwift_callback():
    code = request.args.get('code')
    state = request.args.get('state')
    error = request.args.get('error')

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    state_ref = db.collection('zwift_oauth_states').document(state) if state else None
    state_doc = state_ref.get() if state_ref else None
    state_data = (state_doc.to_dict() or {}) if state_doc is not None and state_doc.exists else None
    is_signin = bool(state_data) and state_data.get('mode') == ZWIFT_SIGNIN_MODE

    if error:
        if state_ref is not None and state_data is not None:
            try:
                state_ref.delete()
            except Exception:
                pass
        if is_signin:
            return _zwift_signin_redirect(error='access_denied' if error == 'access_denied' else 'zwift_error')
        return _redirect_link_failed('zwift', 'cancelled' if error == 'access_denied' else 'error')
    if not code or not state:
        return _redirect_link_failed('zwift', 'error')
    if state_data is None:
        return _redirect_link_failed('zwift', 'expired')

    if _oauth_state_expired(state_data):
        state_ref.delete()
        if is_signin:
            return _zwift_signin_redirect(error='expired_state')
        return _redirect_link_failed('zwift', 'expired')

    if not is_signin:
        return _redirect_to_confirm('zwift', state, code)

    zwift_service = get_zwift_service()
    try:
        fetched = _exchange_and_fetch_profile(zwift_service, code)
        if fetched is None:
            return _zwift_signin_redirect(error='token_exchange_failed')
        token_data, profile = fetched
        return _complete_zwift_signin(zwift_service, token_data, profile, state_data.get('intent'))
    finally:
        try:
            state_ref.delete()
        except Exception as exc:
            logger.warning(f"Failed to delete Zwift OAuth state document: {exc}")


@integration_bp.route('/zwift/confirm', methods=['POST'])
def zwift_confirm():
    """Finish connecting Zwift for the logged-in rider who started it."""
    return _confirm_link('zwift_oauth_states', _link_zwift)


def _link_zwift(uid: str, code: str) -> bool:
    user_doc_ref = _resolve_user_doc_ref_from_uid(uid)
    if not user_doc_ref:
        return False
    zwift_service = get_zwift_service()
    fetched = _exchange_and_fetch_profile(zwift_service, code)
    if fetched is None:
        return False
    token_data, profile = fetched
    _persist_zwift_connection(zwift_service, user_doc_ref, uid, token_data, profile)
    return True


@integration_bp.route('/zwift/deauthorize', methods=['POST'])
def zwift_deauthorize():
    try:
        decoded = verify_user_token(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    uid = decoded['uid']
    if not zwift_signin.has_non_zwift_login(uid):
        return jsonify({
            'message': 'Zwift er din login-metode, så den kan ikke afbrydes.',
            'code': 'zwift_is_login_method',
        }), 409

    user_doc_ref = _resolve_user_doc_ref_from_uid(uid)
    if not user_doc_ref:
        return jsonify({'message': 'User not found'}), 404

    token_doc = get_token_doc(user_doc_ref.id) or {}
    refresh_token = token_doc.get('refresh_token')
    revoked = False
    if refresh_token:
        revoked = get_zwift_service().revoke_token(refresh_token)

    delete_token_doc(user_doc_ref.id)

    try:
        user_doc_ref.update({
            'connections.zwift': firestore.DELETE_FIELD,
        })
    except Exception as exc:
        logger.warning(f"Failed to clean up Zwift fields from user doc: {exc}")

    return jsonify({'message': 'Zwift disconnected', 'revoked': revoked}), 200


@integration_bp.route('/zwift/subscriptions/sync', methods=['POST'])
def zwift_sync_subscriptions():
    try:
        decoded = verify_user_token(request)
    except AuthzError as e:
        return jsonify({'message': e.message}), e.status_code

    if not db:
        return jsonify({'error': 'DB not available'}), 500

    uid = decoded['uid']
    user_doc_ref = _resolve_user_doc_ref_from_uid(uid)
    if not user_doc_ref:
        return jsonify({'message': 'User not found'}), 404

    zwift_service = get_zwift_service()
    access_token = get_valid_access_token(user_doc_ref.id, zwift_service)
    if not access_token:
        return jsonify({'message': 'Zwift account not connected'}), 400

    body = request.get_json(silent=True) or {}
    subscribe_activity = bool(body.get('activity', True))
    subscribe_racing = bool(body.get('racingScore', True))
    subscribe_power_curve = bool(body.get('powerCurve', True))

    result: dict[str, dict[str, object]] = {}
    if subscribe_activity:
        status, payload = zwift_service.subscribe_activity(access_token)
        result['activity'] = {'status': status, 'payload': payload}
    if subscribe_racing:
        status, payload = zwift_service.subscribe_racing_score(access_token)
        result['racingScore'] = {'status': status, 'payload': payload}
    if subscribe_power_curve:
        status, payload = zwift_service.subscribe_power_curve(access_token)
        result['powerCurve'] = {'status': status, 'payload': payload}

    user_doc_ref.set(with_schema_version({
        'connections': {
            'zwift': {
                'subscriptions': {
                    'activity': subscribe_activity,
                    'racingScore': subscribe_racing,
                    'powerCurve': subscribe_power_curve,
                    'updatedAt': firestore.SERVER_TIMESTAMP,
                }
            }
        }
    }), merge=True)
    return jsonify({'message': 'Subscription sync complete', 'result': result}), 200


def _try_link_and_verify_activity(
    db_ref: object,
    activity_id: str,
    user_doc_id: str,
    zwift_user_id: str,
) -> None:
    """Find a matching league race for *activity_id* and trigger DR if required.

    Called fire-and-forget after an ActivitySaved webhook is processed.
    All errors are swallowed so they never affect the webhook response.
    """
    try:
        from services.dual_recording_core import (  # noqa: PLC0415 — lazy import avoids circular dep
            _extract_zwift_activity_fields,
            _parse_iso_utc,
            _run_dr_verification_background,
        )

        # Load the stored activity to get start time
        act_doc = db_ref.collection('zwift_activities').document(str(activity_id)).get()
        if not act_doc.exists:
            return
        act_data = (act_doc.to_dict() or {}).get('data') or {}
        fields = _extract_zwift_activity_fields(act_data)
        started_at = fields.get('startedAt')
        if not started_at:
            return

        act_dt = _parse_iso_utc(started_at)
        if not act_dt:
            return

        # Use a slightly wider window: query races on the same day or ±1 day
        from datetime import timedelta as _td
        date_prev = (act_dt - _td(days=1)).strftime('%Y-%m-%d')
        date_next = (act_dt + _td(days=1)).strftime('%Y-%m-%d')

        race_docs = (
            db_ref.collection('races')
            .where('date', '>=', date_prev)
            .where('date', '<=', date_next)
            .stream()
        )

        matched_race_id: str | None = None
        matched_event_start: str | None = None

        for race_doc in race_docs:
            race_data = race_doc.to_dict() or {}
            for cfg in (race_data.get('eventConfiguration') or []):
                event_start_iso = cfg.get('startTime') or race_data.get('date') or ''
                event_dt = _parse_iso_utc(event_start_iso) if event_start_iso else None
                if event_dt is None:
                    # Fall back: treat the race date itself as start (accurate to ±24h)
                    event_dt = _parse_iso_utc(race_data.get('date') or '')
                if event_dt and abs((act_dt - event_dt).total_seconds()) <= 7200:
                    matched_race_id = race_doc.id
                    matched_event_start = event_start_iso or race_data.get('date')
                    break
            if matched_race_id:
                break

        if not matched_race_id:
            return

        # Tag the activity document with the likely race
        db_ref.collection('zwift_activities').document(str(activity_id)).set({
            'likelyRaceId': matched_race_id,
        }, merge=True)

        from services.dual_recording.scope import is_dr_candidate  # noqa: PLC0415
        from services.dual_recording_admin_core import resolve_rider_category_row  # noqa: PLC0415
        from services.liga_categories_core import (  # noqa: PLC0415
            _load_liga_settings,
            _resolve_categories,
            effective_user_category,
        )

        race_doc = db_ref.collection('races').document(matched_race_id).get()
        race_data = race_doc.to_dict() if race_doc.exists else {}

        user_doc = db_ref.collection('users').document(user_doc_id).get()
        user_data = user_doc.to_dict() or {} if user_doc.exists else {}
        canonical_zwift_id = user_data.get('zwiftId') or user_doc_id

        result_category, _ = resolve_rider_category_row(race_data or {}, str(canonical_zwift_id))
        if not result_category and str(user_doc_id) != str(canonical_zwift_id):
            result_category, _ = resolve_rider_category_row(race_data or {}, str(user_doc_id))
        category_for_gate = str(result_category or '').strip()
        if not category_for_gate:
            rank_cats = _resolve_categories(_load_liga_settings(db_ref))
            category_for_gate = effective_user_category(user_data.get('ligaCategory'), rank_cats)

        included, _source = is_dr_candidate(
            db_ref,
            str(canonical_zwift_id),
            category=category_for_gate or None,
            user_data=user_data,
        )
        if not included:
            return

        threading.Thread(
            target=_run_dr_verification_background,
            args=(db_ref, user_doc_id, canonical_zwift_id, str(activity_id),
                  matched_race_id, matched_event_start),
            daemon=True,
        ).start()

        logger.info(
            'Triggered DR verification: activity=%s race=%s rider=%s',
            activity_id, matched_race_id, canonical_zwift_id,
        )
    except Exception as exc:
        logger.error('_try_link_and_verify_activity(%s): %s', activity_id, exc)


def _zwift_subscription_ended(zwift_service, access_token: str | None) -> bool:
    """True only when Zwift says the activity subscription is gone."""
    if not access_token:
        return False
    try:
        status, _payload = zwift_service.get_activity_subscription(access_token)
    except Exception as exc:
        logger.warning("Zwift subscription check failed: %s", exc)
        return False
    return status in (404, 410)


# Real traffic peaks at 70 events a minute in total and 14 for one rider, a few hundred bytes each.
# An event costs at most two Zwift calls, so one address stays under Zwift's 250 calls a minute.
WEBHOOK_MAX_BYTES = 20_000
WEBHOOK_LIMIT_PER_MINUTE = 120
WEBHOOK_RIDER_LIMIT_PER_MINUTE = 20


def _webhook_activity_id(activity_id) -> str | None:
    """The activity ID as digits, or None. It goes into a Zwift API path with the rider's token."""
    text = str(activity_id or '')
    return text if text.isascii() and text.isdigit() and len(text) <= 25 else None


@integration_bp.route('/zwift/webhook', methods=['POST'])
def zwift_webhook():
    if not db:
        return jsonify({'error': 'DB not available'}), 500

    if not allow(f"zwift-webhook:{client_ip()}", limit=WEBHOOK_LIMIT_PER_MINUTE, window_seconds=60):
        return jsonify({'message': 'Too many requests'}), 429
    # The declared size first, so a huge body is never read.
    if (request.content_length or 0) > WEBHOOK_MAX_BYTES or len(request.get_data()) > WEBHOOK_MAX_BYTES:
        return jsonify({'message': 'Payload too large'}), 413

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        payload = {}
    notification_id = payload.get('notificationId')
    if not notification_id:
        return jsonify({'message': 'Missing notificationId'}), 400
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', str(notification_id)):
        return jsonify({'message': 'Invalid notificationId'}), 400

    notif_type = payload.get('notificationType')
    user_id = payload.get('userId')
    activity_id = payload.get('activityId')

    if user_id and not allow(
        f"zwift-webhook-rider:{str(user_id)[:64]}", limit=WEBHOOK_RIDER_LIMIT_PER_MINUTE, window_seconds=60
    ):
        return jsonify({'message': 'Too many requests'}), 429

    db.collection('zwift_webhooks').document(str(notification_id)).set(with_schema_version({
        'notificationId': notification_id,
        'notificationType': notif_type,
        'userId': user_id,
        'activityId': activity_id,
        'payload': payload,
        'receivedAt': firestore.SERVER_TIMESTAMP,
    }), merge=True)

    if notif_type == 'ActivitySaved' and user_id and activity_id:
        activity_id = _webhook_activity_id(activity_id)
        if not activity_id:
            logger.warning("Ignored ActivitySaved webhook %s: invalid activityId", notification_id)
            return '', 204
        try:
            token_docs = (
                db.collection('zwift_tokens')
                .where('zwiftUserId', '==', user_id)
                .limit(1)
                .stream()
            )
            token_doc = next(token_docs, None)
            if token_doc:
                token_owner_id = token_doc.id
                user_doc_id = resolve_canonical_user_doc_id(token_owner_id) or token_owner_id
                zwift_service = get_zwift_service()
                access_token = get_valid_access_token(token_owner_id, zwift_service)
                if access_token:
                    activity = zwift_service.get_user_activity(str(activity_id), access_token)
                    if activity:
                        activity_ref = db.collection('zwift_activities').document(activity_id)
                        owner = (activity_ref.get().to_dict() or {}).get('userId')
                        update = {
                            'activityId': activity_id,
                            'source': 'webhook',
                            'data': activity,
                            'updatedAt': firestore.SERVER_TIMESTAMP,
                        }
                        if owner and owner != user_id:
                            # Zwift does not say whose activity it is, and anyone can post here. Link
                            # both riders, so neither can lock the other out.
                            logger.warning("Activity %s claimed by a second rider", activity_id)
                            update['otherUserIds'] = firestore.ArrayUnion([user_id])
                        else:
                            update['userId'] = user_id
                        activity_ref.set(with_schema_version(update), merge=True)
                        # Try to link activity to a league race and trigger DR if required
                        _try_link_and_verify_activity(db, str(activity_id), user_doc_id, str(user_id))
                    if token_owner_id != user_doc_id:
                        token_payload = get_token_doc(token_owner_id)
                        if token_payload:
                            save_token_doc(user_doc_id, token_payload)
                            delete_token_doc(token_owner_id)
        except Exception as exc:
            logger.error(f"Failed to process ActivitySaved webhook {notification_id}: {exc}")

    elif notif_type in ('RacingScoreUpdated', 'PowerCurveMetricsUpdated') and user_id:
        try:
            token_docs = (
                db.collection('zwift_tokens')
                .where('zwiftUserId', '==', user_id)
                .limit(1)
                .stream()
            )
            token_doc = next(token_docs, None)
            if token_doc:
                token_owner_id = token_doc.id
                user_doc_id = resolve_canonical_user_doc_id(token_owner_id) or token_owner_id
                zwift_service = get_zwift_service()
                access_token = get_valid_access_token(token_owner_id, zwift_service)
                if access_token:
                    # Refresh both profile + power curve for either score or power-curve updates.
                    profile = zwift_service.get_profile(
                        user_access_token=access_token,
                        include_competition_metrics=True,
                        include_achievements=True,
                    )
                    power_profile = zwift_service.get_power_profile(access_token)
                    update: dict = {'updatedAt': firestore.SERVER_TIMESTAMP}
                    if profile:
                        competition = profile.get('competitionMetrics') or {}
                        existing_user = db.collection('users').document(user_doc_id).get().to_dict() or {}
                        existing_zwift_profile = existing_user.get('zwiftProfile') if isinstance(existing_user.get('zwiftProfile'), dict) else {}
                        zwift_profile = _competition_metrics_to_profile(
                            competition, profile, existing_zwift_profile
                        )
                        update['zwiftProfile'] = ensure_drop_level_fields(
                            profile.get('id') or existing_user.get('zwiftId'),
                            zwift_profile,
                        )
                    if power_profile:
                        update['zwiftPowerCurve'] = _power_profile_to_firestore(power_profile)
                    if len(update) > 1:
                        db.collection('users').document(user_doc_id).set(with_schema_version(update), merge=True)
                    if profile:
                        try:
                            append_weight_history_entry(
                                db=db,
                                user_doc_id=user_doc_id,
                                profile_payload=profile,
                                source="racing_profile",
                                trigger=str(notif_type or "profile_refresh"),
                            )
                        except Exception as history_exc:
                            logger.warning(
                                "Failed to append weight history for webhook user %s: %s",
                                user_doc_id,
                                history_exc,
                            )
                    if token_owner_id != user_doc_id:
                        token_payload = get_token_doc(token_owner_id)
                        if token_payload:
                            save_token_doc(user_doc_id, token_payload)
                            delete_token_doc(token_owner_id)
        except Exception as exc:
            logger.error(f"Failed to process RacingScoreUpdated webhook {notification_id}: {exc}")

    elif notif_type == 'UserDisconnected' and user_id:
        try:
            token_docs = (
                db.collection('zwift_tokens')
                .where('zwiftUserId', '==', user_id)
                .limit(1)
                .stream()
            )
            token_doc = next(token_docs, None)
            if token_doc:
                token_owner_id = token_doc.id
                user_doc_id = resolve_canonical_user_doc_id(token_owner_id) or token_owner_id
                zwift_service = get_zwift_service()
                access_token = get_valid_access_token(token_owner_id, zwift_service)
                if not _zwift_subscription_ended(zwift_service, access_token):
                    logger.info(
                        "Ignored UserDisconnected for user %s; subscription still active or unverified",
                        user_doc_id,
                    )
                    return '', 204
                delete_token_doc(token_owner_id)
                if token_owner_id != user_doc_id:
                    delete_token_doc(user_doc_id)
                db.collection('users').document(user_doc_id).set(with_schema_version({
                    'connections': {'zwift': firestore.DELETE_FIELD},
                    'updatedAt': firestore.SERVER_TIMESTAMP,
                }), merge=True)
                logger.info(f"Cleared Zwift connection for user {user_doc_id} after UserDisconnected webhook")
        except Exception as exc:
            logger.error(f"Failed to process UserDisconnected webhook {notification_id}: {exc}")

    return '', 204

# --- ZWIFT GAME DATA ---

@integration_bp.route('/routes', methods=['GET'])
def get_routes():
    game_service = get_zwift_game_service()
    routes = game_service.get_routes()
    return jsonify({'routes': routes}), 200

@integration_bp.route('/jerseys', methods=['GET'])
def get_jerseys():
    game_service = get_zwift_game_service()
    query = request.args.get('q') or request.args.get('query')
    limit_raw = request.args.get('limit')
    try:
        limit = int(limit_raw) if limit_raw is not None else 50
    except (TypeError, ValueError):
        limit = 50
    jerseys = game_service.get_jerseys(query=query, limit=max(1, min(limit, 200)))
    return jsonify({'jerseys': jerseys}), 200

@integration_bp.route('/segments', methods=['GET'])
def get_segments():
    route_id = request.args.get('routeId')
    laps = request.args.get('laps', 1)
    if not route_id: return jsonify({'message': 'Missing routeId'}), 400
    
    game_service = get_zwift_game_service()
    segments = game_service.get_event_segments(route_id, laps=int(laps))
    return jsonify({'segments': segments}), 200

@integration_bp.route('/route-sauce-profile', methods=['GET'])
def get_route_sauce_profile():
    """Sauce elevation line and dictionary segment markers for one route."""
    game_service = get_zwift_game_service()
    route_id = request.args.get('routeId')
    if not route_id:
        route_id = game_service.find_route_id(
            request.args.get('world'),
            request.args.get('route'),
        )
    if not route_id:
        return jsonify({'error': 'Route not found'}), 404

    lap = route_elevation(route_id)
    if len(lap.get('distance') or []) < 2:
        return jsonify({'error': 'No Sauce profile for this route'}), 404

    lead = route_leadin_profile(route_id)
    record = game_service.route_record(route_id) or {}
    lead_in_km = record.get('leadinDistance')
    segments = measured_profile_segments(route_id)
    lead_profile = None
    if len(lead.get('distance') or []) >= 2:
        lead_profile = {'distance': lead['distance'], 'altitude': lead['altitude']}
    return jsonify({
        'routeId': str(route_id),
        'distance': lap['distance'],
        'altitude': lap['altitude'],
        'leadInDistance': lead_in_km,
        'leadInProfile': lead_profile,
        'profileSegments': segments,
    }), 200

@integration_bp.route('/route-profile-segments', methods=['GET'])
def get_route_profile_segments():
    """Measured sprint/climb positions for the elevation chart. Kilometres from the banner."""
    route_id = request.args.get('routeId')
    if not route_id:
        return jsonify({'message': 'Missing routeId'}), 400
    return jsonify({'segments': measured_profile_segments(route_id)}), 200

@integration_bp.route('/route-leadin-elevation', methods=['GET'])
def get_route_leadin_elevation():
    """Pens-to-banner elevation. Distances are metres from the pens."""
    route_id = request.args.get('routeId')
    if not route_id:
        return jsonify({'message': 'Missing routeId'}), 400
    return jsonify(leadin_elevation(route_id)), 200

@integration_bp.route('/route-segment-spline', methods=['GET'])
def get_route_segment_spline():
    """Arc positions for every segment the route rides, including ones zwift-data cannot place."""
    route_id = request.args.get('routeId')
    if not route_id:
        return jsonify({'message': 'Missing routeId'}), 400
    return jsonify({'segments': segment_spline_positions(route_id)}), 200

@integration_bp.route('/route-time-estimates', methods=['GET'])
def get_route_time_estimates():
    route_name = request.args.get('routeName')
    if not route_name: return jsonify({'message': 'Missing routeName'}), 400

    service = get_zwift_insider_service()
    return jsonify(service.get_time_estimates(route_name)), 200

# --- CLUBS ---

EXTRA_CLUBS = [
    {'name': 'Fjallasúkklufelagið', 'district': '', 'type': ''},
    {'name': 'Norðstrok', 'district': '', 'type': ''},
    {'name': 'Sersambandið fyri súkkling og triathlon', 'district': '', 'type': ''},
    {'name': 'Tórshavnar súkklu- og triathlonfelag', 'district': '', 'type': ''},
    {'name': 'Troy', 'district': '', 'type': ''},
    {'name': 'Vága súkklufelag', 'district': '', 'type': ''},
]

@integration_bp.route('/clubs', methods=['GET'])
def get_clubs():
    try:
        response = requests.get('https://dcumedlem.sportstiming.dk/clubs', timeout=10)
        response.raise_for_status()

        soup = BeautifulSoup(response.content, 'html.parser')
        table = soup.find('table')
        if not table: return jsonify({'message': 'Could not find clubs table'}), 500

        clubs = []
        rows = table.find_all('tr')[1:]
        for row in rows:
            cols = row.find_all('td')
            if len(cols) >= 3:
                clubs.append({
                    'name': cols[0].get_text(strip=True),
                    'district': cols[1].get_text(strip=True),
                    'type': cols[2].get_text(strip=True)
                })

        existing_names = {c['name'] for c in clubs}
        for extra in EXTRA_CLUBS:
            if extra['name'] not in existing_names:
                clubs.append(extra)

        clubs.sort(key=lambda c: c['name'].lower())
        return jsonify({'clubs': clubs}), 200
    except Exception as e:
        return jsonify({'message': f'Failed to fetch clubs: {str(e)}'}), 500


# Sub-modules that add routes to integration_bp (imported last: they import integration_bp).
from routes import bot_routes as _bot_routes, discord_routes as _discord_routes  # noqa: E402, F401
