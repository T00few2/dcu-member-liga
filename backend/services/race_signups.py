"""League race signup persistence and Zwift sync.

Firestore is the roster. Zwift batch-register/unregister is write-only.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

import pytz
from google.cloud.firestore_v1.base_query import FieldFilter

from extensions import db, get_zwift_service
from services.results.special_races import (
    DIVISION_RATING_LEAGUE,
    DIVISION_RATING_VELO2,
    race_uses_velo2,
    velo2_category,
)
from services.special_divisions import SpecialDivisionContext

import logging

logger = logging.getLogger(__name__)

_COPENHAGEN_TZ = pytz.timezone("Europe/Copenhagen")
_BATCH_SIZE = 250
# Zwift documents max 250 publicIds per call, but also returns this on smaller
# batches (HTTP 500). Splitting the same IDs succeeds.
_PROFILE_CAP_ERROR = "max.batch.signup.profiles.exceeded"
SIGNUP_PENDING = "pending"
SIGNUP_REGISTERED = "registered"
SIGNUP_FAILED = "failed"
# Kept on the site while an admin restricts the rider; never on a Zwift pen.
SIGNUP_HELD = "held"
OPEN_SIGNUP_STATUSES = {SIGNUP_PENDING, SIGNUP_REGISTERED, SIGNUP_FAILED}

NO_PEN_TO_LEAVE_ERROR = (
    "Rider is restricted but the signup has no Zwift pen or public ID, so it can't be taken off Zwift."
)
RESTRICTED_STILL_ON_ZWIFT_MESSAGE = (
    "Du er udelukket fra løb, men vi kunne ikke tage dig af Zwift-starten endnu. Kontakt admin."
)

HELD_SIGNUP_MESSAGE = (
    "Tilmelding gemt, men du kan ikke køre løb før restriktionen er ophævet. Kontakt admin."
)


class SignupError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_race_date(date_val: Any) -> datetime | None:
    """Parse race.date; naive strings are Europe/Copenhagen local time."""
    if date_val is None:
        return None
    if isinstance(date_val, datetime):
        return date_val if date_val.tzinfo else date_val.replace(tzinfo=timezone.utc)
    if hasattr(date_val, "seconds") and not isinstance(date_val, str):
        return datetime.fromtimestamp(date_val.seconds, tz=timezone.utc)
    if isinstance(date_val, dict) and "seconds" in date_val:
        try:
            return datetime.fromtimestamp(float(date_val["seconds"]), tz=timezone.utc)
        except (TypeError, ValueError):
            return None
    if isinstance(date_val, str):
        try:
            dt = datetime.fromisoformat(date_val.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = _COPENHAGEN_TZ.localize(dt)
            return dt.astimezone(timezone.utc)
        except (ValueError, AttributeError):
            return None
    return None


def is_race_past(race_data: dict[str, Any], now: datetime | None = None) -> bool:
    race_date = parse_race_date(race_data.get("date"))
    if race_date is None:
        return False
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return race_date < now_utc


def event_mode(race_data: dict[str, Any]) -> str:
    return str(race_data.get("eventMode") or "single").strip().lower()


def pre_register_allowed(race_data: dict[str, Any]) -> bool:
    return bool(race_data.get("preRegisterAllowed"))


def race_has_event_id(race_data: dict[str, Any]) -> bool:
    if str(race_data.get("eventId") or "").strip():
        return True
    for cfg in race_data.get("eventConfiguration") or []:
        if isinstance(cfg, dict) and str(cfg.get("eventId") or "").strip():
            return True
    for group in race_data.get("raceGroups") or []:
        if isinstance(group, dict) and str(group.get("eventId") or "").strip():
            return True
    return False


def _signups_col(race_id: str):
    return db.collection("races").document(str(race_id)).collection("signups")


def is_race_restricted(user_data: dict[str, Any] | None) -> bool:
    """True while an admin has restricted this rider from racing."""
    restriction = (user_data or {}).get("raceRestriction")
    return isinstance(restriction, dict) and restriction.get("active") is True


def _zwift_user_id(user_data: dict[str, Any]) -> str:
    return str(
        user_data.get("zwiftUserId")
        or ((user_data.get("connections") or {}).get("zwift") or {}).get("userId")
        or ""
    ).strip()


def _zwift_id(user_data: dict[str, Any], user_doc_id: str) -> str:
    return str(user_data.get("zwiftId") or user_doc_id or "").strip()


def _extract_zwift_message(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in ("message", "error", "detail", "description"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _routing():
    from routes import races as races_mod

    return races_mod


def resolve_target(
    race_data: dict[str, Any],
    user_category: str,
    zwift_service,
) -> tuple[str | None, str | None, str | None]:
    """Return (subgroup_id, event_id, error_message)."""
    races_mod = _routing()
    _sg, event_id, _secret = races_mod._pick_mode_config_for_user(race_data, user_category)
    subgroup_id, error = races_mod._resolve_signup_subgroup_id(race_data, user_category, zwift_service)
    return subgroup_id, (str(event_id).strip() or None) if event_id else None, error


def _needs_category_for_event(race_data: dict[str, Any]) -> bool:
    return event_mode(race_data) in {"multi", "grouped"}


def _is_profile_cap(status: int, payload: dict[str, Any]) -> bool:
    if status == 200:
        return False
    return (_extract_zwift_message(payload) or "") == _PROFILE_CAP_ERROR


def _merge_register_halves(
    left_status: int,
    left_payload: dict[str, Any],
    left_ids: list[str],
    right_status: int,
    right_payload: dict[str, Any],
    right_ids: list[str],
) -> tuple[int, dict[str, Any]]:
    unknown: list[str] = []
    rejected: list[str] = []
    for status, payload, ids in (
        (left_status, left_payload, left_ids),
        (right_status, right_payload, right_ids),
    ):
        if status == 200:
            found = payload.get("unknownPublicIds")
            if isinstance(found, list):
                unknown.extend(str(x) for x in found)
            found_rejected = payload.get("rejectedPublicIds")
            if isinstance(found_rejected, list):
                rejected.extend(str(x) for x in found_rejected)
            continue
        if _is_profile_cap(status, payload):
            rejected.extend(ids)
            continue
        return status, payload
    result: dict[str, Any] = {"unknownPublicIds": unknown}
    if rejected:
        result["rejectedPublicIds"] = rejected
    return 200, result


def _register_chunk(zwift_service, subgroup_id: str, public_ids: list[str]) -> tuple[int, dict[str, Any]]:
    """Register one chunk, splitting if Zwift rejects the batch as too large."""
    if not public_ids:
        return 200, {"unknownPublicIds": []}
    status, payload = zwift_service.batch_register_participants(
        event_subgroup_id=subgroup_id,
        public_ids=public_ids,
    )
    payload = payload if isinstance(payload, dict) else {}
    if status == 200 or len(public_ids) == 1 or not _is_profile_cap(status, payload):
        return status, payload
    mid = len(public_ids) // 2
    left_status, left_payload = _register_chunk(zwift_service, subgroup_id, public_ids[:mid])
    right_status, right_payload = _register_chunk(zwift_service, subgroup_id, public_ids[mid:])
    return _merge_register_halves(
        left_status,
        left_payload,
        public_ids[:mid],
        right_status,
        right_payload,
        public_ids[mid:],
    )


def _batch_register(zwift_service, subgroup_id: str, public_ids: list[str]) -> tuple[int, dict[str, Any]]:
    unknown: list[str] = []
    rejected: list[str] = []
    for i in range(0, len(public_ids), _BATCH_SIZE):
        chunk = public_ids[i:i + _BATCH_SIZE]
        status, payload = _register_chunk(zwift_service, subgroup_id, chunk)
        if status != 200:
            return status, payload if isinstance(payload, dict) else {}
        ids = payload.get("unknownPublicIds") if isinstance(payload, dict) else None
        if isinstance(ids, list):
            unknown.extend(str(x) for x in ids)
        capped = payload.get("rejectedPublicIds") if isinstance(payload, dict) else None
        if isinstance(capped, list):
            rejected.extend(str(x) for x in capped)
    result: dict[str, Any] = {"unknownPublicIds": unknown}
    if rejected:
        result["rejectedPublicIds"] = rejected
    return 200, result


def _batch_unregister(zwift_service, subgroup_id: str, public_ids: list[str]) -> tuple[int, dict[str, Any]]:
    last_status = 200
    last_payload: dict[str, Any] = {}
    for i in range(0, len(public_ids), _BATCH_SIZE):
        chunk = public_ids[i:i + _BATCH_SIZE]
        last_status, last_payload = zwift_service.batch_unregister_participants(
            event_subgroup_id=subgroup_id,
            public_ids=chunk,
        )
        if last_status != 200:
            return last_status, last_payload if isinstance(last_payload, dict) else {}
    return last_status, last_payload if isinstance(last_payload, dict) else {}


NO_VELO2_ERROR = (
    "Du har ingen vELO2-rating på ZwiftRacing.app endnu, så du kan ikke tilmelde dig dette løb."
)


def _refresh_velo2(user_data: dict[str, Any], user_doc_id: str) -> dict[str, Any]:
    """Fetch one rider from ZwiftRacing and store the vELO2 fields. Never raises."""
    zwift_id = str(user_data.get("zwiftId") or user_doc_id or "").strip()
    if not zwift_id:
        return user_data
    try:
        from extensions import zr_service
        from services.zwiftracing import velo2_fields_from_payload

        payload = zr_service.get_rider_data(zwift_id) or {}
        if "velo" not in payload:
            payload = payload.get("data") or payload
        fields = velo2_fields_from_payload(payload)
        if db and user_doc_id:
            db.collection("users").document(str(user_doc_id)).set(
                {"zwiftRacing": fields}, merge=True,
            )
        return {**user_data, "zwiftRacing": {**(user_data.get("zwiftRacing") or {}), **fields}}
    except Exception as exc:
        logger.warning("vELO2 refresh failed for %s: %s", zwift_id, exc)
        return user_data


def signup_category(
    race_data: dict[str, Any],
    user_data: dict[str, Any],
    ctx: SpecialDivisionContext | None = None,
) -> str:
    """Division a rider races in for this race.

    Special events with divisionRating == "velo2" use the event's division
    grouping of vELO2 categories (A, B, …), or the higher division the rider
    chose for the event. All other races use the effective league division.
    Pass ``ctx`` to reuse one loaded event across a batch of riders.
    """
    if race_uses_velo2(race_data):
        if ctx is None:
            ctx = SpecialDivisionContext.for_race(db, race_data)
        return ctx.division_for(user_data) or ""
    return _routing()._resolve_effective_user_category(user_data.get("ligaCategory")) or ""


def _write_signup(race_id: str, zwift_id: str, payload: dict[str, Any]) -> None:
    _signups_col(race_id).document(str(zwift_id)).set(payload, merge=True)


def signup_division_rating(race_data: dict[str, Any]) -> str:
    """Which rating the signup's ligaCategory was taken from: "velo2" or "league"."""
    return DIVISION_RATING_VELO2 if race_uses_velo2(race_data) else DIVISION_RATING_LEAGUE


def _refresh_signup_division(
    race_id: str,
    zwift_id: str,
    stored: dict[str, Any] | None,
    category: str,
    race_data: dict[str, Any],
) -> None:
    """Write ligaCategory + divisionRating when a signup stays in its pen but they changed."""
    rating = signup_division_rating(race_data)
    stored = stored or {}
    if not category:
        return
    if str(stored.get("ligaCategory") or "") == category and stored.get("divisionRating") == rating:
        return
    _write_signup(race_id, zwift_id, {"ligaCategory": category, "divisionRating": rating})


def _register_one(
    *,
    race_id: str,
    race_data: dict[str, Any],
    user_data: dict[str, Any],
    user_doc_id: str,
    zwift_service,
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    if race_uses_velo2(race_data) and not velo2_category(user_data):
        user_data = _refresh_velo2(user_data, user_doc_id)
        if not velo2_category(user_data):
            raise SignupError(NO_VELO2_ERROR, 400)
    user_category = signup_category(race_data, user_data)
    zwift_id = _zwift_id(user_data, user_doc_id)
    zwift_user_id = _zwift_user_id(user_data)
    name = str(user_data.get("name") or "").strip()
    club = str(user_data.get("club") or "").strip()
    now = _iso_now()

    base = {
        "zwiftId": zwift_id,
        "raceId": str(race_id),
        "zwiftUserId": zwift_user_id,
        "name": name,
        "club": club,
        "ligaCategory": user_category,
        "divisionRating": signup_division_rating(race_data),
        "signedUpAt": (existing or {}).get("signedUpAt") or now,
    }

    current_status = str((existing or {}).get("status") or "")
    stored_sg = str((existing or {}).get("subgroupId") or "").strip()

    subgroup_id, event_id, subgroup_error = resolve_target(race_data, user_category, zwift_service)
    event_ready = bool(subgroup_id)

    if not event_ready:
        if pre_register_allowed(race_data):
            if _needs_category_for_event(race_data) and race_has_event_id(race_data) and not user_category:
                payload = {
                    **base,
                    "status": SIGNUP_FAILED,
                    "lastError": "No liga category assigned yet — cannot pick a Zwift pen.",
                    "subgroupId": stored_sg,
                    "eventId": str((existing or {}).get("eventId") or ""),
                }
                _write_signup(race_id, zwift_id, payload)
                raise SignupError(payload["lastError"], 400)
            payload = {
                **base,
                "status": SIGNUP_PENDING,
                "lastError": "",
                "subgroupId": stored_sg,
                "eventId": str((existing or {}).get("eventId") or event_id or ""),
            }
            _write_signup(race_id, zwift_id, payload)
            return {
                "status": SIGNUP_PENDING,
                "message": "Tilmeldt — du tilmeldes på Zwift når løbet er oprettet.",
                "subgroupId": None,
            }
        raise SignupError(subgroup_error or "No event/subgroup configuration found for rider category", 400)

    if current_status == SIGNUP_REGISTERED and stored_sg and stored_sg == str(subgroup_id):
        _refresh_signup_division(race_id, zwift_id, existing, user_category, race_data)
        return {
            "status": SIGNUP_REGISTERED,
            "message": "Allerede tilmeldt.",
            "subgroupId": stored_sg,
        }

    if _needs_category_for_event(race_data) and not user_category:
        payload = {
            **base,
            "status": SIGNUP_FAILED,
            "lastError": "No liga category assigned yet — cannot pick a Zwift pen.",
            "subgroupId": stored_sg,
            "eventId": str(event_id or ""),
        }
        _write_signup(race_id, zwift_id, payload)
        raise SignupError(payload["lastError"], 400)

    status_code, zwift_payload = _batch_register(zwift_service, str(subgroup_id), [zwift_user_id])
    unknown_ids = zwift_payload.get("unknownPublicIds") if isinstance(zwift_payload, dict) else None
    unknown_ids = unknown_ids if isinstance(unknown_ids, list) else []

    if status_code != 200:
        err = _extract_zwift_message(zwift_payload) or f"Zwift signup failed ({status_code})"
        payload = {
            **base,
            "status": SIGNUP_FAILED,
            "lastError": err,
            "subgroupId": stored_sg,
            "eventId": str(event_id or ""),
        }
        _write_signup(race_id, zwift_id, payload)
        http = status_code if status_code in {400, 401, 403, 404, 409, 422, 500} else 502
        raise SignupError(err, http)

    if zwift_user_id in unknown_ids:
        payload = {
            **base,
            "status": SIGNUP_FAILED,
            "lastError": "Zwift did not recognize your public ID.",
            "subgroupId": str(subgroup_id),
            "eventId": str(event_id or ""),
        }
        _write_signup(race_id, zwift_id, payload)
        return {
            "status": SIGNUP_FAILED,
            "message": payload["lastError"],
            "subgroupId": str(subgroup_id),
            "unknownPublicIds": unknown_ids,
        }

    payload = {
        **base,
        "status": SIGNUP_REGISTERED,
        "lastError": "",
        "subgroupId": str(subgroup_id),
        "eventId": str(event_id or ""),
        "zwiftRegisteredAt": now,
    }
    _write_signup(race_id, zwift_id, payload)
    return {
        "status": SIGNUP_REGISTERED,
        "message": "Signup completed in Zwift.",
        "subgroupId": str(subgroup_id),
        "unknownPublicIds": unknown_ids,
    }


def signup_rider(race_id: str, user_doc_id: str, user_data: dict[str, Any]) -> dict[str, Any]:
    if not db:
        raise SignupError("DB not available", 500)
    race_doc = db.collection("races").document(str(race_id)).get()
    if not race_doc.exists:
        raise SignupError("Race not found", 404)
    race_data = race_doc.to_dict() or {}

    if is_race_past(race_data):
        raise SignupError("Cannot sign up for a past race", 400)

    if str(((user_data.get("registration") or {}).get("status") or "")).strip().lower() != "complete":
        raise SignupError("User is not fully registered", 403)

    zwift_user_id = _zwift_user_id(user_data)
    if not zwift_user_id:
        raise SignupError("Missing zwiftUserId. Reconnect Zwift first.", 400)

    zwift_id = _zwift_id(user_data, user_doc_id)
    if not zwift_id:
        raise SignupError("Missing zwiftId", 400)

    existing_doc = _signups_col(race_id).document(zwift_id).get()
    existing = existing_doc.to_dict() if existing_doc.exists else None

    if is_race_restricted(user_data):
        return _hold_new_signup(
            race_id=str(race_id),
            race_data=race_data,
            user_data=user_data,
            zwift_id=zwift_id,
            zwift_user_id=zwift_user_id,
            existing=existing,
        )

    zwift_service = get_zwift_service()
    return _register_one(
        race_id=str(race_id),
        race_data=race_data,
        user_data=user_data,
        user_doc_id=str(user_doc_id),
        zwift_service=zwift_service,
        existing=existing,
    )


def _hold_new_signup(
    *,
    race_id: str,
    race_data: dict[str, Any],
    user_data: dict[str, Any],
    zwift_id: str,
    zwift_user_id: str,
    existing: dict[str, Any] | None,
) -> dict[str, Any]:
    """Save a restricted rider's signup; a signup that may be on a pen leaves Zwift first."""
    existing_status = str((existing or {}).get("status") or "")
    if existing_status == SIGNUP_HELD:
        return {"status": SIGNUP_HELD, "message": HELD_SIGNUP_MESSAGE, "subgroupId": None}
    existing_sg = str((existing or {}).get("subgroupId") or "").strip()
    if existing_status in OPEN_SIGNUP_STATUSES and _may_be_on_pen(existing_status, existing_sg):
        # Restricted after signing up but not yet held: take them off the pen now.
        hold_rider_signups(zwift_id, race_ids={race_id})
        after = _signups_col(race_id).document(zwift_id).get()
        stored = after.to_dict() if getattr(after, "exists", False) else {}
        if str((stored or {}).get("status") or "") == SIGNUP_HELD:
            return {"status": SIGNUP_HELD, "message": HELD_SIGNUP_MESSAGE, "subgroupId": None}
        return {
            "status": str((stored or {}).get("status") or existing_status),
            "message": RESTRICTED_STILL_ON_ZWIFT_MESSAGE,
            "subgroupId": str((stored or {}).get("subgroupId") or "") or None,
        }
    try:
        category = signup_category(race_data, user_data)
    except Exception as exc:  # category is informational while held
        logger.warning("Could not resolve division for held signup %s on %s: %s", zwift_id, race_id, exc)
        category = ""
    now = _iso_now()
    _write_signup(
        race_id,
        zwift_id,
        {
            "zwiftId": zwift_id,
            "raceId": str(race_id),
            "zwiftUserId": zwift_user_id,
            "name": str(user_data.get("name") or "").strip(),
            "club": str(user_data.get("club") or "").strip(),
            "ligaCategory": category,
            "divisionRating": signup_division_rating(race_data),
            "signedUpAt": (existing or {}).get("signedUpAt") or now,
            "status": SIGNUP_HELD,
            "heldFromStatus": existing_status if existing_status in OPEN_SIGNUP_STATUSES else SIGNUP_PENDING,
            "heldAt": now,
            "subgroupId": "",
            "lastError": "",
        },
    )
    return {"status": SIGNUP_HELD, "message": HELD_SIGNUP_MESSAGE, "subgroupId": None}


def _may_be_on_pen(status: str, subgroup_id: str) -> bool:
    """A signup with a stored pen may still be on Zwift, whatever its status.

    A failed unsignup or a half-failed pen move leaves status "failed" with the pen.
    """
    return bool(subgroup_id) or status == SIGNUP_REGISTERED


def _leave_pen_before_hold(service_for, status: str, subgroup_id: str, public_id: str) -> str | None:
    """Take a signup off its Zwift pen before holding it. Returns an error, or None when off.

    ``service_for`` is called only when Zwift is needed.
    """
    if not _may_be_on_pen(status, subgroup_id):
        return None
    if not (subgroup_id and public_id):
        return NO_PEN_TO_LEAVE_ERROR
    code, payload = _batch_unregister(service_for(), subgroup_id, [public_id])
    if code != 200:
        return _extract_zwift_message(payload) or f"Zwift unregister failed ({code})"
    return None


def _rider_signup_docs(zwift_id: str) -> list[Any]:
    docs = db.collection_group("signups").where("zwiftId", "==", str(zwift_id)).stream()
    return [d for d in docs if str((d.to_dict() or {}).get("zwiftId") or d.id) == str(zwift_id)]


def hold_rider_signups(
    zwift_id: str,
    *,
    race_ids: set[str] | None = None,
    zwift_service: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Take a restricted rider off the Zwift pens of races that have not started.

    Signups stay on the site with status "held" so they can be restored later.
    A signup whose Zwift unregister fails keeps its status and records the error.
    """
    summary: dict[str, Any] = {"held": [], "failed": [], "kept": []}
    if not db or not str(zwift_id or "").strip():
        return summary
    service = zwift_service
    user_doc = db.collection("users").document(str(zwift_id)).get()
    profile_public_id = _zwift_user_id(user_doc.to_dict() or {}) if getattr(user_doc, "exists", False) else ""
    for doc in _rider_signup_docs(zwift_id):
        data = doc.to_dict() or {}
        status = str(data.get("status") or "")
        race_id = _signup_race_id(doc, data)
        if not race_id or (race_ids is not None and race_id not in race_ids):
            continue
        if status not in OPEN_SIGNUP_STATUSES:
            continue
        race_doc = db.collection("races").document(race_id).get()
        if not getattr(race_doc, "exists", False):
            continue
        race_data = race_doc.to_dict() or {}
        entry = {"raceId": race_id, "raceName": str(race_data.get("name") or race_id)}
        if is_race_past(race_data, now):
            summary["kept"].append({**entry, "reason": "started"})
            continue

        subgroup_id = str(data.get("subgroupId") or "").strip()
        public_id = str(data.get("zwiftUserId") or profile_public_id or "").strip()

        def service_for():
            nonlocal service
            if service is None:
                service = get_zwift_service()
            return service

        err = _leave_pen_before_hold(service_for, status, subgroup_id, public_id)
        if err:
            # Never mark held while the rider may still be on a pen; retried next time.
            _write_signup(race_id, str(zwift_id), {"lastError": err})
            summary["failed"].append({**entry, "reason": err})
            continue

        _write_signup(
            race_id,
            str(zwift_id),
            {
                "status": SIGNUP_HELD,
                "heldFromStatus": status,
                "heldAt": _iso_now(),
                "subgroupId": "",
                "lastError": "",
            },
        )
        summary["held"].append({**entry, "fromStatus": status})
    return summary


def release_rider_signups(
    zwift_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Put a rider's held signups back on Zwift for races that have not started.

    Held signups become pending and each affected race is synced, which picks
    the pen from the rider's current division. Races without a Zwift event yet
    leave the signup pending until the event is attached.
    """
    summary: dict[str, Any] = {"released": [], "failed": [], "kept": []}
    if not db or not str(zwift_id or "").strip():
        return summary
    races: list[tuple[str, str, dict[str, Any]]] = []
    for doc in _rider_signup_docs(zwift_id):
        data = doc.to_dict() or {}
        if str(data.get("status") or "") != SIGNUP_HELD:
            continue
        race_id = _signup_race_id(doc, data)
        if not race_id:
            continue
        race_doc = db.collection("races").document(race_id).get()
        if not getattr(race_doc, "exists", False):
            continue
        race_data = race_doc.to_dict() or {}
        race_name = str(race_data.get("name") or race_id)
        if is_race_past(race_data, now):
            summary["kept"].append({"raceId": race_id, "raceName": race_name, "reason": "started"})
            continue
        _write_signup(race_id, str(zwift_id), {"status": SIGNUP_PENDING, "lastError": "", "releasedAt": _iso_now()})
        races.append((race_id, race_name, race_data))

    for race_id, race_name, race_data in races:
        entry = {"raceId": race_id, "raceName": race_name}
        try:
            if race_has_event_id(race_data):
                sync_race_signups(race_id, include_reroutes=False)
        except SignupError as exc:
            summary["failed"].append({**entry, "reason": exc.message})
            continue
        except Exception as exc:
            logger.warning("Release sync failed race=%s rider=%s: %s", race_id, zwift_id, exc)
            summary["failed"].append({**entry, "reason": str(exc)})
            continue
        doc = _signups_col(race_id).document(str(zwift_id)).get()
        data = doc.to_dict() if getattr(doc, "exists", False) else {}
        status = str((data or {}).get("status") or "")
        if status == SIGNUP_FAILED:
            summary["failed"].append({**entry, "reason": str((data or {}).get("lastError") or "")})
        else:
            summary["released"].append({**entry, "status": status})
    return summary


def unsignup_rider(race_id: str, user_doc_id: str, user_data: dict[str, Any]) -> dict[str, Any]:
    if not db:
        raise SignupError("DB not available", 500)
    race_doc = db.collection("races").document(str(race_id)).get()
    if not race_doc.exists:
        raise SignupError("Race not found", 404)

    zwift_id = _zwift_id(user_data, user_doc_id)
    if not zwift_id:
        raise SignupError("Missing zwiftId", 400)

    signup_ref = _signups_col(race_id).document(zwift_id)
    signup_doc = signup_ref.get()
    if not signup_doc.exists:
        return {"message": "Not signed up", "status": "absent"}

    data = signup_doc.to_dict() or {}
    subgroup_id = str(data.get("subgroupId") or "").strip()
    zwift_user_id = str(data.get("zwiftUserId") or _zwift_user_id(user_data) or "").strip()

    # Any signup with a stored pen may still be on Zwift (e.g. "failed" after an
    # earlier refused unsignup). Leave it first; never drop the roster row while on a pen.
    if subgroup_id:
        if not zwift_user_id:
            signup_ref.set({"lastError": NO_PEN_TO_LEAVE_ERROR}, merge=True)
            raise SignupError(NO_PEN_TO_LEAVE_ERROR, 409)
        zwift_service = get_zwift_service()
        status_code, payload = _batch_unregister(zwift_service, subgroup_id, [zwift_user_id])
        if status_code != 200:
            err = _extract_zwift_message(payload) or f"Zwift unregister failed ({status_code})"
            signup_ref.set({"lastError": err, "status": SIGNUP_FAILED}, merge=True)
            http = status_code if status_code in {400, 401, 403, 404, 409, 422, 500} else 502
            raise SignupError(err, http)

    signup_ref.delete()
    return {"message": "Afmeldt", "status": "removed"}


def list_race_signups(race_id: str) -> list[dict[str, Any]]:
    if not db:
        raise SignupError("DB not available", 500)
    race_doc = db.collection("races").document(str(race_id)).get()
    if not race_doc.exists:
        raise SignupError("Race not found", 404)
    out: list[dict[str, Any]] = []
    for doc in _signups_col(race_id).stream():
        data = doc.to_dict() or {}
        if str(data.get("status") or "") == SIGNUP_HELD:
            # Held riders are not racing; keep why private to admins.
            continue
        out.append(
            {
                "zwiftId": str(data.get("zwiftId") or doc.id),
                "name": str(data.get("name") or ""),
                "club": str(data.get("club") or ""),
                "ligaCategory": str(data.get("ligaCategory") or ""),
                "status": str(data.get("status") or ""),
            }
        )
    return out


def list_my_signups(zwift_id: str) -> dict[str, dict[str, str]]:
    if not db:
        raise SignupError("DB not available", 500)
    if not zwift_id:
        return {}
    result: dict[str, dict[str, str]] = {}
    docs = db.collection_group("signups").where("zwiftId", "==", str(zwift_id)).stream()
    for doc in docs:
        data = doc.to_dict() or {}
        race_id = str(data.get("raceId") or "").strip()
        if not race_id:
            try:
                race_id = str(doc.reference.parent.parent.id)
            except Exception:
                continue
        result[race_id] = {"status": str(data.get("status") or "")}
    return result


def _signup_race_id(doc, data: dict[str, Any]) -> str:
    race_id = str(data.get("raceId") or "").strip()
    if race_id:
        return race_id
    try:
        return str(doc.reference.parent.parent.id)
    except Exception:
        return ""


def _count_active_signups(race_id: str) -> int:
    query = _signups_col(race_id).where(
        filter=FieldFilter("status", "in", [SIGNUP_PENDING, SIGNUP_REGISTERED])
    )
    return int(query.count().get()[0][0].value)


def count_signups_by_race() -> dict[str, int]:
    """Active (pending + registered) signup counts keyed by race id.

    Firestore does the counting: about two reads per race, instead of one for every
    signup of the season. This is called on every visit to the race calendar.
    """
    if not db:
        raise SignupError("DB not available", 500)
    race_ids = [str(doc.id) for doc in db.collection("races").select([]).stream()]
    if not race_ids:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(race_ids))) as pool:
        counts = dict(zip(race_ids, pool.map(_count_active_signups, race_ids)))
    return {race_id: n for race_id, n in counts.items() if n}


def _has_pending_or_failed(race_id: str) -> bool:
    for doc in _signups_col(race_id).stream():
        status = str((doc.to_dict() or {}).get("status") or "")
        if status in {SIGNUP_PENDING, SIGNUP_FAILED}:
            return True
    return False


def _refresh_divisions_without_event(race_id: str, race_data: dict[str, Any]) -> int | None:
    """Re-take the division of open signups on a race that has no Zwift event yet.

    A signup made before the race was attached to a special event (or before the
    divisions were regrouped) keeps the division it was taken under. Nothing can be
    registered on Zwift yet, so only ligaCategory/divisionRating are rewritten.

    Registered signups are left alone: their division records the Zwift pen they are in,
    which results score them by. They can only move once the race has event IDs again.
    Returns how many signups changed, or None when the race has no pending/failed signups.
    """
    docs = [
        d for d in _signups_col(race_id).stream()
        if str((d.to_dict() or {}).get("status") or "") in {SIGNUP_PENDING, SIGNUP_FAILED}
    ]
    if not docs:
        return None
    ctx = SpecialDivisionContext.for_race(db, race_data) if race_uses_velo2(race_data) else None
    rating = signup_division_rating(race_data)
    updated = 0
    for doc in docs:
        data = doc.to_dict() or {}
        zwift_id = str(data.get("zwiftId") or doc.id)
        udoc = db.collection("users").document(zwift_id).get()
        if not getattr(udoc, "exists", False):
            continue
        category = signup_category(race_data, udoc.to_dict() or {}, ctx)
        if not category:
            continue
        if str(data.get("ligaCategory") or "") == category and data.get("divisionRating") == rating:
            continue
        _write_signup(race_id, zwift_id, {"ligaCategory": category, "divisionRating": rating})
        updated += 1
    return updated


def sync_race_signups(race_id: str, *, include_reroutes: bool = True) -> dict[str, Any]:
    """Register pending/failed (and optionally re-route registered) riders on Zwift."""
    if not db:
        raise SignupError("DB not available", 500)
    race_doc = db.collection("races").document(str(race_id)).get()
    if not race_doc.exists:
        raise SignupError("Race not found", 404)
    race_data = race_doc.to_dict() or {}
    if not race_has_event_id(race_data):
        updated = _refresh_divisions_without_event(race_id, race_data)
        if updated is None:
            raise SignupError("No Zwift event configured for this race", 400)
        return {
            "registered": 0,
            "failed": 0,
            "skipped": 0,
            "moved": 0,
            "errors": [],
            "noZwiftEvent": True,
            "divisionsUpdated": updated,
        }

    zwift_service = get_zwift_service()

    registered = 0
    failed = 0
    skipped = 0
    moved = 0
    errors: list[str] = []

    signup_docs = list(_signups_col(race_id).stream())
    if not signup_docs:
        return {
            "registered": 0,
            "failed": 0,
            "skipped": 0,
            "moved": 0,
            "errors": [],
        }

    special_ctx = SpecialDivisionContext.for_race(db, race_data) if race_uses_velo2(race_data) else None

    user_ids = [str((d.to_dict() or {}).get("zwiftId") or d.id) for d in signup_docs]
    users_by_id: dict[str, dict[str, Any]] = {}
    for uid in user_ids:
        udoc = db.collection("users").document(uid).get()
        if udoc.exists:
            users_by_id[uid] = udoc.to_dict() or {}

    unregister_by_sg: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    register_by_sg: dict[str, list[tuple[str, str, dict[str, Any], str]]] = {}

    for doc in signup_docs:
        data = doc.to_dict() or {}
        zwift_id = str(data.get("zwiftId") or doc.id)
        user_data = users_by_id.get(zwift_id) or {}
        status = str(data.get("status") or "")
        stored_sg = str(data.get("subgroupId") or "").strip()
        public_id = str(data.get("zwiftUserId") or _zwift_user_id(user_data) or "").strip()
        category = (
            signup_category(race_data, user_data, special_ctx) if user_data
            else str(data.get("ligaCategory") or "")
        )
        # Without the rider's profile the stored division is reused as is, so it keeps the
        # rating it was taken under; only a freshly computed division gets the race's rating.
        division_rating = signup_division_rating(race_data) if user_data else data.get("divisionRating")

        if status == SIGNUP_HELD:
            skipped += 1
            continue

        if is_race_restricted(user_data):
            # Safety net: a restricted rider never goes onto a Zwift pen. Same rules as
            # restricting them: started races are left alone, held only once off Zwift.
            held = hold_rider_signups(zwift_id, race_ids={str(race_id)}, zwift_service=zwift_service)
            for row in held.get("failed") or []:
                failed += 1
                errors.append(f"{zwift_id}: {row.get('reason')}")
            skipped += len(held.get("held") or []) + len(held.get("kept") or [])
            continue

        if status == SIGNUP_REGISTERED and not include_reroutes:
            skipped += 1
            continue

        subgroup_id, event_id, subgroup_error = resolve_target(race_data, category, zwift_service)

        if _needs_category_for_event(race_data) and not category:
            err = "No liga category assigned yet — cannot pick a Zwift pen."
            _write_signup(
                race_id,
                zwift_id,
                {
                    **data,
                    "status": SIGNUP_FAILED,
                    "lastError": err,
                    "ligaCategory": category,
                },
            )
            failed += 1
            errors.append(f"{zwift_id}: {err}")
            continue

        if not subgroup_id:
            err = subgroup_error or "Could not determine event subgroup for signup"
            _write_signup(
                race_id,
                zwift_id,
                {
                    **data,
                    "status": SIGNUP_FAILED,
                    "lastError": err,
                    "ligaCategory": category,
                },
            )
            failed += 1
            errors.append(f"{zwift_id}: {err}")
            continue

        if not public_id:
            err = "Missing zwiftUserId"
            _write_signup(race_id, zwift_id, {**data, "status": SIGNUP_FAILED, "lastError": err})
            failed += 1
            errors.append(f"{zwift_id}: {err}")
            continue

        if status == SIGNUP_REGISTERED and stored_sg == str(subgroup_id):
            # Already in the right pen; still record the division it was taken under.
            if user_data:
                _refresh_signup_division(race_id, zwift_id, data, category, race_data)
            skipped += 1
            continue

        meta = {
            "data": data,
            "event_id": str(event_id or ""),
            "category": category,
            "division_rating": division_rating,
            "user_data": user_data,
        }
        if status == SIGNUP_REGISTERED and stored_sg and stored_sg != str(subgroup_id):
            unregister_by_sg.setdefault(stored_sg, []).append((zwift_id, public_id, meta))
        register_by_sg.setdefault(str(subgroup_id), []).append((zwift_id, public_id, meta, str(subgroup_id)))

    for old_sg, riders in unregister_by_sg.items():
        ids = [public_id for _zid, public_id, _meta in riders]
        status_code, payload = _batch_unregister(zwift_service, old_sg, ids)
        if status_code != 200:
            err = _extract_zwift_message(payload) or f"Zwift unregister failed ({status_code})"
            for zwift_id, _pid, meta in riders:
                _write_signup(
                    race_id,
                    zwift_id,
                    {
                        **meta["data"],
                        "status": SIGNUP_FAILED,
                        "lastError": err,
                    },
                )
                failed += 1
                errors.append(f"{zwift_id}: {err}")
            # Drop them from the register queue
            drop = {zid for zid, _pid, _meta in riders}
            for sg, items in list(register_by_sg.items()):
                register_by_sg[sg] = [row for row in items if row[0] not in drop]

    for new_sg, riders in register_by_sg.items():
        ids = [public_id for _zid, public_id, _meta, _sg in riders]
        status_code, payload = _batch_register(zwift_service, new_sg, ids)
        unknown = payload.get("unknownPublicIds") if isinstance(payload, dict) else None
        unknown_set = {str(x) for x in unknown} if isinstance(unknown, list) else set()
        rejected = payload.get("rejectedPublicIds") if isinstance(payload, dict) else None
        rejected_set = {str(x) for x in rejected} if isinstance(rejected, list) else set()
        now = _iso_now()
        if status_code != 200:
            err = _extract_zwift_message(payload) or f"Zwift signup failed ({status_code})"
            for zwift_id, _pid, meta, _sg in riders:
                _write_signup(
                    race_id,
                    zwift_id,
                    {
                        **meta["data"],
                        "status": SIGNUP_FAILED,
                        "lastError": err,
                        "ligaCategory": meta["category"],
                    },
                )
                failed += 1
                errors.append(f"{zwift_id}: {err}")
            continue
        for zwift_id, public_id, meta, _sg in riders:
            if public_id in rejected_set:
                err = _PROFILE_CAP_ERROR
                _write_signup(
                    race_id,
                    zwift_id,
                    {
                        **meta["data"],
                        "status": SIGNUP_FAILED,
                        "lastError": err,
                        "ligaCategory": meta["category"],
                    },
                )
                failed += 1
                errors.append(f"{zwift_id}: {err}")
                continue
            if public_id in unknown_set:
                err = "Zwift did not recognize public ID"
                _write_signup(
                    race_id,
                    zwift_id,
                    {
                        **meta["data"],
                        "status": SIGNUP_FAILED,
                        "lastError": err,
                        "ligaCategory": meta["category"],
                    },
                )
                failed += 1
                errors.append(f"{zwift_id}: {err}")
                continue
            prev_status = str(meta["data"].get("status") or "")
            prev_sg = str(meta["data"].get("subgroupId") or "").strip()
            was_move = prev_status == SIGNUP_REGISTERED and prev_sg and prev_sg != new_sg
            _write_signup(
                race_id,
                zwift_id,
                {
                    **meta["data"],
                    "status": SIGNUP_REGISTERED,
                    "lastError": "",
                    "subgroupId": new_sg,
                    "eventId": meta["event_id"],
                    "ligaCategory": meta["category"],
                    "divisionRating": meta["division_rating"],
                    "zwiftRegisteredAt": now,
                    "zwiftId": zwift_id,
                    "raceId": str(race_id),
                    "zwiftUserId": public_id,
                    "name": str((meta["user_data"] or {}).get("name") or meta["data"].get("name") or ""),
                    "club": str((meta["user_data"] or {}).get("club") or meta["data"].get("club") or ""),
                    "signedUpAt": meta["data"].get("signedUpAt") or now,
                },
            )
            if was_move:
                moved += 1
            else:
                registered += 1

    return {
        "registered": registered,
        "failed": failed,
        "skipped": skipped,
        "moved": moved,
        "errors": errors,
    }


def maybe_sync_after_race_save(race_id: str, race_data: dict[str, Any]) -> dict[str, Any] | None:
    """Inline sync after admin save. Never raises — returns summary or None."""
    try:
        if not race_has_event_id(race_data):
            return None
        if not _has_pending_or_failed(race_id):
            return None
        return sync_race_signups(race_id, include_reroutes=False)
    except SignupError as e:
        logger.warning("Signup sync after save skipped race=%s: %s", race_id, e.message)
        return {"registered": 0, "failed": 0, "skipped": 0, "moved": 0, "errors": [e.message]}
    except Exception as e:
        logger.warning("Signup sync after save failed race=%s: %s", race_id, e)
        return {"registered": 0, "failed": 0, "skipped": 0, "moved": 0, "errors": [str(e)]}


def _join_race_names(rows: list[dict[str, Any]]) -> str:
    names = [str(row.get("raceName") or "løbet") for row in rows]
    if len(names) <= 1:
        return names[0] if names else "løbet"
    if len(names) == 2:
        return f"{names[0]} og {names[1]}"
    return ", ".join(names[:-1]) + f" og {names[-1]}"


def category_change_message(category: str, summary: dict[str, Any]) -> str:
    """Danish confirmation after a rider changes division."""
    parts = [f"Kategori opdateret til {category}."]
    moved = [row for row in (summary.get("moved") or []) if row.get("penChanged")]
    kept = list(summary.get("kept") or [])
    failed = list(summary.get("failed") or [])
    if moved:
        parts.append(f"Zwift-starten er flyttet for {_join_race_names(moved)}.")
    if len(kept) == 1:
        parts.append(
            f"{_join_race_names(kept)} er allerede startet, så du bliver i den start, og løbet tæller der."
        )
    elif kept:
        parts.append(
            f"{_join_race_names(kept)} er allerede startet, så du bliver i de starter, og løbene tæller der."
        )
    if len(failed) == 1:
        parts.append(
            f"Zwift afviste flytningen for {_join_race_names(failed)}, så du bliver i den start, og løbet tæller der."
        )
    elif failed:
        parts.append(
            f"Zwift afviste flytningen for {_join_race_names(failed)}, så du bliver i de starter, og løbene tæller der."
        )
    return " ".join(parts)


def _reroute_signup(
    *,
    zwift_id: str,
    race_id: str,
    race_data: dict[str, Any],
    data: dict[str, Any],
    status: str,
    category: str,
    service: Any,
    now: datetime | None,
    summary: dict[str, list[dict[str, Any]]],
) -> None:
    """Move one open signup to the pen for ``category``; record the outcome in ``summary``."""
    race_name = str(race_data.get("name") or race_id)
    entry = {"raceId": race_id, "raceName": race_name}
    if is_race_past(race_data, now):
        summary["kept"].append({**entry, "reason": "started"})
        return

    current_sg = str(data.get("subgroupId") or "").strip()
    public_id = str(data.get("zwiftUserId") or "").strip()
    if status == SIGNUP_REGISTERED and service is None:
        summary["failed"].append({**entry, "reason": "Zwift er ikke tilgængelig"})
        return

    try:
        subgroup_id, event_id, error = resolve_target(race_data, category, service)
    except Exception as exc:
        logger.warning("Could not resolve pen for %s on %s: %s", zwift_id, race_id, exc)
        if status == SIGNUP_REGISTERED:
            summary["failed"].append({**entry, "reason": str(exc)})
            return
        subgroup_id, event_id, error = None, None, str(exc)

    target_sg = str(subgroup_id or "").strip()
    if status == SIGNUP_REGISTERED and target_sg and target_sg != current_sg:
        if not public_id:
            summary["failed"].append({**entry, "reason": "Mangler Zwift-bruger"})
            return
        status_code, payload = _batch_register(service, target_sg, [public_id])
        if status_code != 200:
            reason = _extract_zwift_message(payload) or f"Zwift signup failed ({status_code})"
            summary["failed"].append({**entry, "reason": reason})
            return
        warning = ""
        if current_sg:
            old_code, old_payload = _batch_unregister(service, current_sg, [public_id])
            if old_code != 200:
                warning = _extract_zwift_message(old_payload) or f"Zwift unregister failed ({old_code})"
                logger.warning(
                    "Moved %s onto %s but old pen %s stayed: %s",
                    zwift_id,
                    target_sg,
                    current_sg,
                    warning,
                )
        _write_signup(
            race_id,
            str(zwift_id),
            {
                "ligaCategory": category,
                "divisionRating": signup_division_rating(race_data),
                "subgroupId": target_sg,
                "eventId": str(event_id or data.get("eventId") or ""),
                "status": SIGNUP_REGISTERED,
                "lastError": warning,
                "zwiftRegisteredAt": _iso_now(),
            },
        )
        summary["moved"].append({**entry, "penChanged": True, "subgroupId": target_sg})
        return

    if status == SIGNUP_REGISTERED and current_sg and not target_sg:
        summary["failed"].append({**entry, "reason": error or "Kunne ikke finde Zwift-starten"})
        return

    pen_changed = bool(target_sg and current_sg and target_sg != current_sg and status == SIGNUP_REGISTERED)
    update: dict[str, Any] = {
        "ligaCategory": category,
        "divisionRating": signup_division_rating(race_data),
    }
    if target_sg:
        update["subgroupId"] = target_sg
    if event_id:
        update["eventId"] = str(event_id)
    _write_signup(race_id, str(zwift_id), update)
    summary["moved"].append({**entry, "penChanged": pen_changed, "subgroupId": target_sg or current_sg})


def _hold_instead_of_reroute(
    zwift_id: str,
    summary: dict[str, list[dict[str, Any]]],
    *,
    race_ids: set[str] | None = None,
    service: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """A restricted rider is never moved onto a pen: retry taking them off instead.

    Covers signups still "registered" because an earlier Zwift unregister failed.
    """
    held = hold_rider_signups(zwift_id, race_ids=race_ids, zwift_service=service, now=now)
    summary["failed"].extend(held.get("failed") or [])
    return summary


def reroute_open_signups(
    zwift_id: str,
    category: str,
    *,
    zwift_service: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Move Zwift pens for races that have not started.

    A race that has started, or a Zwift register that fails, keeps its current
    pen and signup division. Results follow that signup.
    """
    summary: dict[str, list[dict[str, Any]]] = {"moved": [], "kept": [], "failed": []}
    if not db or not str(zwift_id or "").strip() or not str(category or "").strip():
        return summary

    service = zwift_service
    if service is None:
        try:
            service = get_zwift_service()
        except Exception as exc:
            logger.warning("Zwift unavailable for pen reroute: %s", exc)
            service = None

    user_doc = db.collection("users").document(str(zwift_id)).get()
    if getattr(user_doc, "exists", False) and is_race_restricted(user_doc.to_dict() or {}):
        return _hold_instead_of_reroute(str(zwift_id), summary, service=service, now=now)

    try:
        docs = list(db.collection_group("signups").where("zwiftId", "==", str(zwift_id)).stream())
    except Exception as exc:
        logger.warning("Could not list signups for %s: %s", zwift_id, exc)
        summary["failed"].append({"raceId": "", "raceName": "kommende løb", "reason": str(exc)})
        return summary

    for doc in docs:
        data = doc.to_dict() or {}
        if str(data.get("zwiftId") or doc.id) != str(zwift_id):
            continue
        status = str(data.get("status") or "")
        if status not in OPEN_SIGNUP_STATUSES:
            continue
        race_id = _signup_race_id(doc, data)
        if not race_id:
            continue
        race_doc = db.collection("races").document(race_id).get()
        if not getattr(race_doc, "exists", False):
            continue
        race_data = race_doc.to_dict() or {}
        if race_uses_velo2(race_data):
            # vELO2 races do not follow the league division.
            continue
        _reroute_signup(
            zwift_id=str(zwift_id),
            race_id=race_id,
            race_data=race_data,
            data=data,
            status=status,
            category=category,
            service=service,
            now=now,
            summary=summary,
        )

    return summary


def reroute_special_signups(
    zwift_id: str,
    user_data: dict[str, Any],
    event_id: str,
    *,
    zwift_service: Any | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Move this rider's open signups in a vELO2 special event to their current division.

    Used after the rider (or an admin) changes their division choice. Races that
    have started keep their pen.
    """
    from services.special_divisions import event_races

    summary: dict[str, list[dict[str, Any]]] = {"moved": [], "kept": [], "failed": []}
    if not db or not str(zwift_id or "").strip() or not event_id:
        return summary

    service = zwift_service
    if service is None:
        try:
            service = get_zwift_service()
        except Exception as exc:
            logger.warning("Zwift unavailable for special reroute: %s", exc)
            service = None

    if is_race_restricted(user_data):
        race_ids = {str(r.get("id") or "") for r in event_races(db, event_id)}
        return _hold_instead_of_reroute(str(zwift_id), summary, race_ids=race_ids, service=service, now=now)

    for race in event_races(db, event_id):
        race_id = str(race.get("id") or "")
        if not race_uses_velo2(race):
            continue
        doc = _signups_col(race_id).document(str(zwift_id)).get()
        if not getattr(doc, "exists", False):
            continue
        data = doc.to_dict() or {}
        status = str(data.get("status") or "")
        if status not in OPEN_SIGNUP_STATUSES:
            continue
        category = signup_category(race, user_data)
        if not category:
            summary["failed"].append({
                "raceId": race_id,
                "raceName": str(race.get("name") or race_id),
                "reason": NO_VELO2_ERROR,
            })
            continue
        _reroute_signup(
            zwift_id=str(zwift_id),
            race_id=race_id,
            race_data=race,
            data=data,
            status=status,
            category=category,
            service=service,
            now=now,
            summary=summary,
        )
    return summary
