"""Specials: division grouping for vELO2 special events, and riders choosing a higher division."""
from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from flask import Blueprint, jsonify, request
from firebase_admin import firestore

from authz import AuthzError, require_admin, verify_user_token
from extensions import db
from services.race_structure import race_category_labels
from services.race_signups import (
    SIGNUP_PENDING,
    SIGNUP_REGISTERED,
    category_change_message,
    is_race_past,
    race_has_event_id,
    reroute_special_signups,
)
from services.results.special_races import VELO2_CATEGORY_ORDER, velo2_category
from services.special_divisions import (
    DivisionConfigError,
    SpecialDivisionContext,
    chosen_categories,
    division_for_category,
    division_names,
    division_options,
    divisions_confirmed,
    effective_division,
    base_division,
    event_divisions,
    event_locked,
    event_races,
    is_velo2_special_event,
    load_choices,
    load_event,
    rider_division_info,
    save_choice,
    validate_divisions,
)
from services.zwift_tokens import resolve_user_doc_id_from_auth_uid

logger = logging.getLogger(__name__)

specials_bp = Blueprint("specials", __name__)

OPEN_STATUSES = {SIGNUP_PENDING, SIGNUP_REGISTERED}


def _require_admin():
    require_admin(request)


def _velo2_event_or_404(event_id: str) -> tuple[dict[str, Any] | None, Any]:
    event = load_event(db, event_id)
    if not event or not is_velo2_special_event(event):
        return None, (jsonify({"message": "Ikke et special-event med vELO2-divisioner"}), 404)
    return event, None


def race_configured_categories(race: dict[str, Any]) -> list[str]:
    """Category names the race has a Zwift pen for, in the order they are configured.

    Same reading as results and signups (``race_category_labels``): grouped races use
    ``raceGroups[].categories[].category``, multi-mode races ``eventConfiguration[].customCategory``.
    """
    return race_category_labels(race)


def _users_by_zwift_id() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for doc in db.collection("users").stream():
        data = doc.to_dict() or {}
        zid = str(data.get("zwiftId") or doc.id).strip()
        # A leftover login doc (id = auth uid) can carry the same zwiftId without any vELO2 data;
        # the rider's own doc is the one keyed by the zwiftId.
        if zid and (zid not in out or doc.id == zid):
            out[zid] = {**data, "zwiftId": zid}
    return out


def _race_summary(
    race: dict[str, Any],
    ctx: SpecialDivisionContext,
    users: dict[str, dict[str, Any]],
    event_riders: dict[str, tuple[str, str]],
) -> dict[str, Any]:
    """Signups per division, how many sit in the wrong pen, and pen/division mismatches.

    Adds each signed-up rider to ``event_riders`` (zwiftId -> vELO2 category and chosen
    category, "" without a choice), so the event total counts a rider once however many of
    its races they signed up for.
    """
    by_division: Counter[str] = Counter()
    stale = 0
    stale_registered = 0
    no_velo2 = 0
    total = 0
    for doc in db.collection("races").document(race["id"]).collection("signups").stream():
        data = doc.to_dict() or {}
        if str(data.get("status") or "") not in OPEN_STATUSES:
            continue
        total += 1
        zid = str(data.get("zwiftId") or doc.id)
        user = users.get(zid)
        current = ctx.division_for(user) if user else None
        if not current:
            no_velo2 += 1
            continue
        by_division[current] += 1
        event_riders[zid] = (str(velo2_category(user)).title(), ctx.choices.get(zid) or "")
        if str(data.get("ligaCategory") or "") != current or data.get("divisionRating") != "velo2":
            stale += 1
            if str(data.get("status") or "") == SIGNUP_REGISTERED:
                stale_registered += 1
    configured = race_configured_categories(race)
    names = division_names(ctx.event)
    return {
        "id": race["id"],
        "name": str(race.get("name") or race["id"]),
        "date": race.get("date"),
        "started": is_race_past(race),
        "hasZwiftEvent": race_has_event_id(race),
        "configuredCategories": configured,
        # Divisions riders can be placed in but the race has no pen for: those riders cannot sign up.
        "missingPens": [n for n in names if n not in configured],
        "signups": total,
        "signupsByDivision": dict(by_division),
        "staleSignups": stale,
        # Of those, already registered on Zwift: only a sync with event IDs can move them.
        "staleRegistered": stale_registered,
        "signupsWithoutVelo2": no_velo2,
    }


def _overview(event: dict[str, Any]) -> dict[str, Any]:
    races = event_races(db, event["id"])
    users = _users_by_zwift_id()
    choices = load_choices(db, event["id"])
    ctx = SpecialDivisionContext(event, chosen_categories(event, choices))

    category_counts: Counter[str] = Counter()
    without_velo2 = 0
    for user in users.values():
        if not str(((user.get("registration") or {}).get("status") or "")).lower() == "complete":
            continue
        cat = velo2_category(user)
        if cat:
            category_counts[cat] += 1
        else:
            without_velo2 += 1

    event_riders: dict[str, tuple[str, str]] = {}
    race_rows = [_race_summary(r, ctx, users, event_riders) for r in races]

    choice_rows = []
    for zid, doc in choices.items():
        user = users.get(zid) or {}
        base = base_division(user, event)
        chosen = division_for_category(event, ctx.choices.get(zid)) or ""
        choice_rows.append({
            "zwiftId": zid,
            "name": str(user.get("name") or zid),
            "baseDivision": base,
            "chosenDivision": chosen,
            # A merge can put the chosen division and the rider's own together.
            "valid": bool(chosen and chosen in division_options(event, base) and chosen != base),
            "setBy": doc.get("setBy"),
            "updatedAt": doc.get("updatedAt"),
        })
    choice_rows.sort(key=lambda r: r["name"].lower())

    return {
        "event": {
            "id": event["id"],
            "name": str(event.get("name") or ""),
            "divisions": event_divisions(event),
            "divisionsConfirmed": divisions_confirmed(event),
            "locked": event_locked(races),
        },
        "categoryOrder": VELO2_CATEGORY_ORDER,
        "riderCountsByCategory": {c: category_counts.get(c, 0) for c in VELO2_CATEGORY_ORDER},
        "ridersWithoutVelo2": without_velo2,
        # Distinct riders signed up for at least one race; not the sum of the races' counts.
        # By category and choice, not division, so the admin page can count an unsaved grouping.
        "signedUpRiders": [
            {"category": cat, "chosenCategory": choice or None, "riders": n}
            for (cat, choice), n in sorted(Counter(event_riders.values()).items())
        ],
        "races": race_rows,
        "choices": choice_rows,
    }


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

@specials_bp.route("/admin/specials", methods=["GET"])
def list_specials():
    try:
        _require_admin()
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code
    if not db:
        return jsonify({"message": "DB not available"}), 500
    events = []
    for doc in db.collection("stageRaces").where("seasonClass", "==", "special").stream():
        event = {**(doc.to_dict() or {}), "id": doc.id}
        if is_velo2_special_event(event):
            events.append({
                "id": doc.id,
                "name": str(event.get("name") or ""),
                "resultsPhase": event.get("resultsPhase"),
                "divisionsConfirmed": divisions_confirmed(event),
            })
    events.sort(key=lambda e: e["name"].lower())
    return jsonify({"events": events}), 200


@specials_bp.route("/admin/specials/<event_id>", methods=["GET"])
def special_overview(event_id: str):
    try:
        _require_admin()
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code
    if not db:
        return jsonify({"message": "DB not available"}), 500
    event, err = _velo2_event_or_404(event_id)
    if err:
        return err
    try:
        return jsonify(_overview(event)), 200
    except Exception as e:
        logger.exception("Special overview failed for %s", event_id)
        return jsonify({"message": str(e)}), 500


@specials_bp.route("/admin/specials/<event_id>/divisions", methods=["PUT"])
def save_special_divisions(event_id: str):
    try:
        _require_admin()
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code
    if not db:
        return jsonify({"message": "DB not available"}), 500
    event, err = _velo2_event_or_404(event_id)
    if err:
        return err
    body = request.get_json(silent=True) or {}
    update: dict[str, Any] = {}
    if "divisions" in body:
        try:
            update["divisions"] = validate_divisions(body.get("divisions"))
        except DivisionConfigError as exc:
            return jsonify({"message": str(exc)}), 400
    if "divisionsConfirmed" in body:
        update["divisionsConfirmed"] = bool(body.get("divisionsConfirmed"))
    if not update:
        return jsonify({"message": "Intet at gemme"}), 400
    update["updatedAt"] = firestore.SERVER_TIMESTAMP
    db.collection("stageRaces").document(event_id).set(update, merge=True)
    fresh = load_event(db, event_id) or event
    return jsonify({"message": "Divisioner gemt", **_overview(fresh)}), 200


@specials_bp.route("/admin/specials/<event_id>/choices/<zwift_id>", methods=["DELETE"])
def clear_special_choice(event_id: str, zwift_id: str):
    try:
        _require_admin()
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code
    if not db:
        return jsonify({"message": "DB not available"}), 500
    event, err = _velo2_event_or_404(event_id)
    if err:
        return err
    save_choice(db, event, zwift_id, None)
    user_doc = db.collection("users").document(str(zwift_id)).get()
    summary = {"moved": [], "kept": [], "failed": []}
    if getattr(user_doc, "exists", False):
        user = {**(user_doc.to_dict() or {}), "zwiftId": str(zwift_id)}
        summary = reroute_special_signups(str(zwift_id), user, event_id)
    return jsonify({"message": "Valget er nulstillet", "signupReroute": summary, **_overview(event)}), 200


# ---------------------------------------------------------------------------
# Rider
# ---------------------------------------------------------------------------

def _auth_user() -> tuple[str, dict[str, Any]]:
    decoded = verify_user_token(request)
    uid = str(decoded.get("uid") or "").strip()
    if not uid:
        raise AuthzError("Invalid auth token", 401)
    user_doc_id = resolve_user_doc_id_from_auth_uid(uid) or uid
    doc = db.collection("users").document(str(user_doc_id)).get()
    if not getattr(doc, "exists", False):
        raise AuthzError("User profile not found", 404)
    data = doc.to_dict() or {}
    return str(user_doc_id), {**data, "zwiftId": str(data.get("zwiftId") or user_doc_id)}


@specials_bp.route("/special-events/<event_id>/my-division", methods=["PUT"])
def choose_special_division(event_id: str):
    """Rider picks a division for the whole event: their vELO2 division or a higher one.

    Body: {"division": "B"} to race higher, or {"division": null} to go back to the vELO2 division.
    """
    if not db:
        return jsonify({"message": "DB not available"}), 500
    try:
        _doc_id, user = _auth_user()
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code
    event, err = _velo2_event_or_404(event_id)
    if err:
        return err

    races = event_races(db, event_id)
    if not divisions_confirmed(event):
        return jsonify({"message": "Divisionerne er ikke fastlagt endnu."}), 409
    if event_locked(races):
        return jsonify({"message": "Eventet er startet, så divisionen kan ikke ændres."}), 409

    base = base_division(user, event)
    if not base:
        return jsonify({"message": "Du har ingen vELO2-rating på ZwiftRacing.app endnu."}), 400

    body = request.get_json(silent=True) or {}
    wanted = str(body.get("division") or "").strip() or None
    options = division_options(event, base)
    if wanted and wanted not in options:
        return jsonify({"message": f"Du kan vælge {', '.join(options)} (din vELO2-division er {base})."}), 400

    zid = user["zwiftId"]
    save_choice(db, event, zid, None if (not wanted or wanted == base) else wanted)
    division = effective_division(user, event, wanted)
    try:
        summary = reroute_special_signups(zid, user, event_id)
    except Exception as exc:
        logger.exception("Special pen reroute failed for %s: %s", zid, exc)
        summary = {"moved": [], "kept": [], "failed": [{"raceId": "", "raceName": "løbene", "reason": str(exc)}]}

    message = category_change_message(division or base, summary).replace("Kategori opdateret", "Division opdateret")
    return jsonify({
        "message": message,
        "signupReroute": summary,
        "specialDivision": rider_division_info(db, event, user, races=races),
    }), 200
