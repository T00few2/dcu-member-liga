from __future__ import annotations

import logging

from flask import jsonify, request
from firebase_admin import firestore

from authz import AuthzError, verify_user_token
from extensions import db, stats_queue
from services.division_agent import queue as division_queue
from services.category_engine import ZR_CATEGORIES, assignment_floor_category, cats_from_defs, serialize_liga_category
from services.liga_categories_core import _load_liga_settings, _resolve_categories
from services.results.special_races import velo2_category
from services.special_divisions import rider_special_divisions


def _safe_notices(zwift_id: str | None, user_data: dict) -> list:
    """Never let a notice lookup break the profile."""
    try:
        from services.notices import active_notices_for

        return active_notices_for(db, zwift_id, user_data)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Notices lookup failed: %s", exc)
        return []


def _safe_special_divisions(user_data: dict) -> dict:
    """Never let a special-event lookup break the profile."""
    try:
        return rider_special_divisions(db, user_data)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Special divisions lookup failed: %s", exc)
        return {}
from services.policy_store import (
    POLICY_DATA_POLICY,
    POLICY_PUBLIC_RESULTS,
    PolicyError,
    get_policy_meta,
)
from services.schema_validation import log_schema_issues, validate_user_doc, with_schema_version
from services.user_service import UserService
from services.club_kits import rider_can_enter_unlock_code, rider_club_kit_payload
from services.zwift_drop_levels import ensure_drop_level_fields
from services.users_profile_core import (
    _connected_zwift_id_from_user_data,
    _enrich_user_with_zwiftracing,
    _gw_flagged_timestamp,
    _latest_published_post_id,
    _normalize_zwift_id,
    _sw_flagged_timestamp,
    _trainer_requires_dual_recording,
)
from services.zwift_tokens import (
    delete_token_doc,
    get_token_doc,
    resolve_user_doc_id_from_auth_uid,
    save_token_doc,
)
from services.request_models import (
    DualRecordingOptInRequest,
    MarkNewsReadRequest,
    SelectCategoryRequest,
    SignupRequest,
    UpdateConsentsRequest,
    parse_body,
)
from routes.users import users_bp
from services import email_change, email_verification
from utils.email_sender import EmailConfigError, EmailSendError, send_plain_email

logger = logging.getLogger(__name__)


@users_bp.route("/profile", methods=["GET"])
def get_profile():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        try:
            policy_meta = get_policy_meta(db)
        except PolicyError as e:
            return jsonify({"message": e.message}), e.status_code

        if not user:
            shell = db.collection("users").document(uid).get()
            if shell.exists:
                shell_data = shell.to_dict() or {}
                shell_conn = (shell_data.get("connections") or {}).get("zwift") or {}
                shell_zwift_id = _connected_zwift_id_from_user_data(shell_data)
                return (
                    jsonify(
                        {
                            "registered": False,
                            "hasDraft": False,
                            "name": shell_data.get("name", ""),
                            "zwiftId": shell_zwift_id,
                            "club": shell_data.get("club", ""),
                            "trainer": (shell_data.get("equipment") or {}).get("trainer", ""),
                            "stravaConnected": bool((shell_data.get("connections") or {}).get("strava")),
                            "discordUsername": ((shell_data.get("connections") or {}).get("discord") or {}).get(
                                "username"),
                            "zwiftConnected": bool(shell_conn.get("connected")),
                            "email": shell_data.get("email"),
                            "emailVerified": bool(shell_data.get("emailVerified")),
                            "requiredDataPolicyVersion": policy_meta.get(POLICY_DATA_POLICY, {}).get(
                                "requiredVersion"
                            ),
                            "requiredPublicResultsConsentVersion": policy_meta.get(
                                POLICY_PUBLIC_RESULTS, {}
                            ).get("requiredVersion"),
                        }
                    ),
                    200,
                )

            return (
                jsonify(
                    {
                        "registered": False,
                        "requiredDataPolicyVersion": policy_meta.get(POLICY_DATA_POLICY, {}).get(
                            "requiredVersion"
                        ),
                        "requiredPublicResultsConsentVersion": policy_meta.get(POLICY_PUBLIC_RESULTS, {}).get(
                            "requiredVersion"
                        ),
                    }
                ),
                200,
            )

        settings = _load_liga_settings(db) if db else {}
        rank_cats = _resolve_categories(settings)
        lc = serialize_liga_category(user._data.get("ligaCategory"), rank_cats)
        zwift_profile = user._data.get("zwiftProfile") if isinstance(user._data.get("zwiftProfile"), dict) else {}
        drop_level = zwift_profile.get("dropLevel")
        try:
            drop_level_int = int(drop_level) if drop_level is not None else None
        except (TypeError, ValueError):
            drop_level_int = None
        club_kit = rider_club_kit_payload(
            club=user.club,
            settings=settings,
            drop_level=drop_level_int,
            can_enter_unlock_code=rider_can_enter_unlock_code(zwift_profile),
        )
        return (
            jsonify(
                {
                    "registered": user.is_registered,
                    "hasDraft": user.registration.get("status") == "draft",
                    "welcomeSeen": user._data.get("welcomeSeen", False),
                    "name": user.name,
                    "zwiftId": user.zwift_id,
                    "club": user.club,
                    "dropLevel": drop_level_int,
                    "clubKit": club_kit,
                    "trainer": user.trainer,
                    "stravaConnected": bool(user._data.get("connections", {}).get("strava")),
                    "zwiftConnected": bool(user._data.get("connections", {}).get("zwift")),
                    "email": user._data.get("email"),
                    "emailVerified": bool(user._data.get("emailVerified")),
                    # Linked Discord account (for the help-channel bot); username only.
                    "discordUsername": ((user._data.get("connections", {}) or {}).get("discord") or {}).get(
                        "username") if (user._data.get("connections", {}) or {}).get("discord") else None,
                    "acceptedCoC": user.registration.get("cocAccepted", False),
                    "acceptedDataPolicy": user.accepted_data_policy,
                    "acceptedPublicResults": user.accepted_public_results,
                    "dataPolicyVersion": user.data_policy_version,
                    "publicResultsConsentVersion": user.public_results_consent_version,
                    "requiredDataPolicyVersion": policy_meta.get(POLICY_DATA_POLICY, {}).get("requiredVersion"),
                    "requiredPublicResultsConsentVersion": policy_meta.get(POLICY_PUBLIC_RESULTS, {}).get(
                        "requiredVersion"
                    ),
                    "weightVerificationStatus": user.verification_status,
                    "weightVerificationVideoLink": user.weight_verification_video_link,
                    "weightVerificationDeadline": user.weight_verification_deadline,
                    "verificationRequests": user.verification_history,
                    "dualRecordingOptIn": bool(user._data.get("dualRecordingOptIn")),
                    "dualRecordingMethod": (
                        user._data.get("dualRecordingMethod")
                        if user._data.get("dualRecordingMethod") in {"direct", "strava", "upload"}
                        else "strava"
                    ),
                    "ligaCategory": lc,
                    # vELO2 category (ZwiftRacing name, e.g. "Sapphire"); None without vELO2.
                    "velo2Category": velo2_category(user._data),
                    # Per open vELO2 special event: the rider's division, options and lock state.
                    "specialDivisions": _safe_special_divisions(user._data),
                    # Admin restriction: signups are held off Zwift. Reason stays admin-only.
                    "raceRestriction": {
                        "active": (user._data.get("raceRestriction") or {}).get("active") is True,
                    },
                    "notices": _safe_notices(user.zwift_id, user._data),
                }
            ),
            200,
        )
    except Exception as e:
        logger.error("Profile Error: %s", e)
        return jsonify({"message": str(e)}), 500


def _signup_email(uid: str, decoded_token: dict) -> str | None:
    """Email for the rider's profile.

    A verified email on the user doc (Zwift sign-in riders confirm one by code)
    wins; otherwise use the login provider's email from the ID token (Google).
    """
    if db:
        try:
            doc_id = resolve_user_doc_id_from_auth_uid(uid) or uid
            data = db.collection("users").document(str(doc_id)).get().to_dict() or {}
            if data.get("emailVerified") and data.get("email"):
                return str(data["email"])
        except Exception as exc:
            logger.warning("Could not read user doc email for %s: %s", uid, exc)
    token_email = decoded_token.get("email")
    return str(token_email) if token_email else None


@users_bp.route("/profile/email/send-code", methods=["POST"])
def send_email_verification_code():
    try:
        decoded_token = verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code
    if not db:
        return jsonify({"message": "Database not available"}), 500

    body = request.get_json(silent=True) or {}
    try:
        result = email_verification.send_code(db, decoded_token["uid"], body.get("email"), send_plain_email)
    except email_verification.EmailVerificationError as e:
        payload = {"message": e.message, "code": e.code}
        if e.retry_after:
            payload["retryAfter"] = e.retry_after
        return jsonify(payload), e.status_code
    except (EmailConfigError, EmailSendError) as e:
        logger.error("Could not send verification email: %s", e)
        return jsonify({"message": "Vi kunne ikke sende emailen lige nu. Prøv igen senere.", "code": "send_failed"}), 503
    return jsonify(result), 200


@users_bp.route("/profile/email/verify", methods=["POST"])
def verify_email_code():
    try:
        decoded_token = verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code
    if not db:
        return jsonify({"message": "Database not available"}), 500

    uid = decoded_token["uid"]
    body = request.get_json(silent=True) or {}
    try:
        email = email_verification.verify_code(db, uid, body.get("code"))
    except email_verification.EmailVerificationError as e:
        return jsonify({"message": e.message, "code": e.code}), e.status_code

    doc_id = str(resolve_user_doc_id_from_auth_uid(uid) or uid)
    user_ref = db.collection("users").document(doc_id)
    old_email = (user_ref.get().to_dict() or {}).get("email")
    user_ref.set(
        {
            "email": email,
            "emailVerified": True,
            "emailVerifiedAt": firestore.SERVER_TIMESTAMP,
            "updatedAt": firestore.SERVER_TIMESTAMP,
        },
        merge=True,
    )
    # Large Zoho mailings go to a standing list that is only ever added to, so
    # take the old address off it (now if possible, else before the next send).
    if email_change.record_email_change(db, doc_id, old_email, email):
        email_change.try_process_pending_unsubscribes(db, keep=[email])
    return jsonify({"email": email, "emailVerified": True}), 200


def _may_claim_zwift_profile(uid: str, zwift_id: str, source_data: dict) -> bool:
    """A profile linked to another login may only be taken over by someone who has logged in
    to that same Zwift account (a rider who switched Google account)."""
    owner = (db.collection("users").document(zwift_id).get().to_dict() or {}).get("authUid")
    if not owner or owner == uid:
        return True
    zwift = (source_data.get("connections") or {}).get("zwift") or {}
    return _normalize_zwift_id(zwift.get("profileId")) == zwift_id


@users_bp.route("/signup", methods=["POST"])
def signup():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        body, err = parse_body(SignupRequest, request.get_json(silent=True) or {})
        if err:
            return err

        name = body.name
        # Never take the Zwift ID from the request: it decides which users/{zwiftId} doc is
        # written. A draft has none; a completed signup uses the one from the Zwift login.
        zwift_id = None
        club = body.club
        trainer = body.trainer
        is_draft = body.draft
        accepted_coc = body.acceptedCoC
        accepted_data_policy = body.acceptedDataPolicy
        accepted_public_results = body.acceptedPublicResults
        data_policy_version = body.dataPolicyVersion
        public_results_consent_version = body.publicResultsConsentVersion

        email = _signup_email(uid, decoded_token)
        if not is_draft and not email:
            return (
                jsonify({"message": "Bekræft din email for at fuldføre registreringen.", "code": "email_required"}),
                400,
            )

        if is_draft:
            if not name:
                return jsonify({"message": "At least a name is required to save progress"}), 400
        else:
            if not name:
                return jsonify({"message": "Missing name"}), 400
            if not club or club == "None":
                return (
                    jsonify(
                        {
                            "message": "Du skal være medlem af en DCU-klub for at deltage. Vælg din klub for at fortsætte."
                        }
                    ),
                    400,
                )

            resolved_doc_id = resolve_user_doc_id_from_auth_uid(uid) or uid
            source_doc = db.collection("users").document(str(resolved_doc_id)).get()
            source_data = source_doc.to_dict() if source_doc.exists else {}
            zwift_id = _connected_zwift_id_from_user_data(source_data)
            if not zwift_id:
                return jsonify({"message": "Connect your Zwift account first"}), 400
            if not _may_claim_zwift_profile(uid, zwift_id, source_data):
                logger.warning("signup refused: %s tried to claim users/%s", uid, zwift_id)
                return jsonify({
                    "message": "Zwift-profilen hører til et andet login. Forbind din Zwift-konto igen.",
                    "code": "zwift_profile_taken",
                }), 409

            if not accepted_coc:
                return jsonify({"message": "You must accept the Code of Conduct."}), 400
            if not accepted_data_policy:
                return jsonify({"message": "You must accept the data policy."}), 400
            if not accepted_public_results:
                return jsonify({"message": "You must accept publication of name and results."}), 400
            try:
                required_versions = get_policy_meta(db)
            except PolicyError as e:
                return jsonify({"message": e.message}), e.status_code
            required_data_policy = required_versions.get(POLICY_DATA_POLICY, {}).get("requiredVersion")
            required_public = required_versions.get(POLICY_PUBLIC_RESULTS, {}).get("requiredVersion")
            if data_policy_version != required_data_policy:
                return (
                    jsonify(
                        {
                            "message": "Data policy version mismatch. Please review and accept the latest policy."
                        }
                    ),
                    400,
                )
            if public_results_consent_version != required_public:
                return (
                    jsonify(
                        {
                            "message": "Public results consent version mismatch. Please review and accept the latest consent."
                        }
                    ),
                    400,
                )

            strava_connected = bool((source_data.get("connections") or {}).get("strava"))
            if not strava_connected:
                return (
                    jsonify(
                        {
                            "message": "Strava connection is required. Connect Strava before completing profile."
                        }
                    ),
                    400,
                )

        if db:
            user_data = {
                "authUid": uid,
                "updatedAt": firestore.SERVER_TIMESTAMP,
            }
            if zwift_id:  # a draft must not blank the ID of an already connected rider
                user_data["zwiftId"] = zwift_id
            if email:
                user_data["email"] = email
            existing_user = UserService.get_user_by_auth_uid(uid)
            if existing_user:
                existing_zwift_user_id = (existing_user.to_dict() or {}).get("zwiftUserId")
                if existing_zwift_user_id:
                    user_data["zwiftUserId"] = existing_zwift_user_id
            else:
                resolved_doc_id = resolve_user_doc_id_from_auth_uid(uid) or uid
                shell_doc = db.collection("users").document(str(resolved_doc_id)).get()
                if shell_doc.exists:
                    shell_zwift_user_id = (shell_doc.to_dict() or {}).get("zwiftUserId")
                    if shell_zwift_user_id:
                        user_data["zwiftUserId"] = shell_zwift_user_id
            if name:
                user_data["name"] = name
            if club:
                user_data["club"] = club
            if trainer:
                user_data["equipment"] = {"trainer": trainer}

            registration = {"cocAccepted": accepted_coc}
            if accepted_data_policy:
                registration["dataPolicy"] = {
                    "version": data_policy_version,
                    "acceptedAt": firestore.SERVER_TIMESTAMP,
                }
            if accepted_public_results:
                registration["publicResultsConsent"] = {
                    "version": public_results_consent_version,
                    "acceptedAt": firestore.SERVER_TIMESTAMP,
                }
            registration["status"] = "draft" if is_draft else "complete"
            user_data["registration"] = registration
            user_data = with_schema_version(user_data)

            doc_id = str(zwift_id) if zwift_id else uid
            doc_ref = db.collection("users").document(doc_id)
            log_schema_issues(logger, f"users/{doc_id} (signup)", validate_user_doc(user_data))

            @firestore.transactional
            def _promote_registration(transaction, ref, data):
                prev_doc = ref.get(transaction=transaction)
                prev_reg_status = (
                    (prev_doc.to_dict() or {}).get("registration", {}).get("status")
                    if prev_doc.exists
                    else None
                )
                newly_registered = not is_draft and prev_reg_status != "complete"
                if newly_registered:
                    # When the rider first completed registration (the division agent's
                    # "new signups" filter); merge keeps it on later profile saves.
                    data = {**data, "registration": {**(data.get("registration") or {}),
                                                     "completedAt": firestore.SERVER_TIMESTAMP}}
                transaction.set(ref, data, merge=True)
                return newly_registered

            is_newly_registered = _promote_registration(db.transaction(), doc_ref, user_data)

            if not is_draft and zwift_id and uid:
                draft_doc = db.collection("users").document(uid).get()
                if draft_doc.exists and draft_doc.id != str(zwift_id):
                    draft_data = draft_doc.to_dict() or {}
                    migrate_payload = {}
                    for key in ("connections", "zwiftUserId", "zwiftProfile", "zwiftPowerCurve"):
                        if key in draft_data:
                            migrate_payload[key] = draft_data[key]
                    if migrate_payload:
                        doc_ref.set(migrate_payload, merge=True)

                    uid_token = get_token_doc(uid)
                    if uid_token:
                        existing_target_token = get_token_doc(str(zwift_id))
                        if not existing_target_token:
                            save_token_doc(str(zwift_id), uid_token)
                        try:
                            delete_token_doc(uid)
                        except Exception:
                            pass
                    try:
                        db.collection("users").document(uid).delete()
                    except Exception:
                        pass
                else:
                    uid_shell = db.collection("users").document(uid).get()
                    if uid_shell.exists and uid_shell.id != str(zwift_id):
                        uid_data = uid_shell.to_dict() or {}
                        migrate_payload = {}
                        for key in ("connections", "zwiftUserId", "zwiftProfile", "zwiftPowerCurve"):
                            if key in uid_data:
                                migrate_payload[key] = uid_data[key]
                        if migrate_payload:
                            doc_ref.set(migrate_payload, merge=True)
                        try:
                            db.collection("users").document(uid).delete()
                        except Exception:
                            pass

                    uid_token = get_token_doc(uid)
                    if uid_token and str(uid) != str(zwift_id):
                        existing_target_token = get_token_doc(str(zwift_id))
                        if not existing_target_token:
                            save_token_doc(str(zwift_id), uid_token)
                        try:
                            delete_token_doc(uid)
                        except Exception:
                            pass

            auth_map_data = {"lastLogin": firestore.SERVER_TIMESTAMP}
            if zwift_id:
                auth_map_data["zwiftId"] = zwift_id
            db.collection("auth_mappings").document(uid).set(auth_map_data, merge=True)

            if not is_draft and zwift_id:
                try:
                    current = db.collection("users").document(str(doc_id)).get().to_dict() or {}
                    profile = current.get("zwiftProfile") if isinstance(current.get("zwiftProfile"), dict) else {}
                    filled = ensure_drop_level_fields(zwift_id, profile)
                    payload = {}
                    if filled.get("dropLevel") is not None and profile.get("dropLevel") is None:
                        for key in ("dropLevel", "achievementLevel", "totalExperiencePoints"):
                            if key in filled:
                                payload[f"zwiftProfile.{key}"] = filled[key]
                    for key in ("gameClientUserAgent", "gameClientPlatform", "canEnterUnlockCode"):
                        if key in filled:
                            payload[f"zwiftProfile.{key}"] = filled[key]
                    if payload:
                        payload["updatedAt"] = firestore.SERVER_TIMESTAMP
                        db.collection("users").document(str(doc_id)).update(payload)
                except Exception as level_err:
                    logger.warning("Drop-level fill on signup failed for %s: %s", doc_id, level_err)

                refreshed_doc = db.collection("users").document(str(doc_id)).get()
                refreshed_data = refreshed_doc.to_dict() if refreshed_doc.exists else {}
                zr = refreshed_data.get("zwiftRacing") or {}
                has_stats = zr.get("max30Rating") not in (None, "N/A", "")

                if is_newly_registered or not has_stats:
                    stored_now = False
                    try:
                        stored_now = _enrich_user_with_zwiftracing(str(doc_id), str(zwift_id))
                    except Exception as enrich_err:
                        logger.warning("Inline ZwiftRacing enrichment failed for %s: %s", doc_id, enrich_err)

                    if not stored_now:
                        stats_queue.enqueue(str(doc_id), str(zwift_id), rider_label=str(zwift_id or doc_id))

                if is_newly_registered:
                    # The division agent reviews new riders (no vELO / few Zwift rides) within minutes.
                    division_queue.safe_enqueue(db, str(zwift_id), "registered")

        return (
            jsonify(
                {
                    "message": "Progress saved"
                    if is_draft
                    else ("Profile updated" if not is_newly_registered else "Signup successful"),
                    "verified": not is_draft,
                    "draft": is_draft,
                    "user": {"name": name, "zwiftId": zwift_id},
                }
            ),
            200,
        )
    except Exception as e:
        logger.error("Signup Error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/consents", methods=["POST"])
def update_consents():
    """Update policy/consent acceptances without changing registration status."""
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        body, err = parse_body(UpdateConsentsRequest, request.get_json(silent=True) or {})
        if err:
            return err
        accepted_data_policy = body.acceptedDataPolicy
        accepted_public_results = body.acceptedPublicResults
        data_policy_version = body.dataPolicyVersion
        public_results_consent_version = body.publicResultsConsentVersion

        try:
            required_versions = get_policy_meta(db)
        except PolicyError as e:
            return jsonify({"message": e.message}), e.status_code
        required_data_policy = required_versions.get(POLICY_DATA_POLICY, {}).get("requiredVersion")
        required_public = required_versions.get(POLICY_PUBLIC_RESULTS, {}).get("requiredVersion")

        if not accepted_data_policy or data_policy_version != required_data_policy:
            return jsonify({"message": "You must accept the latest data policy."}), 400
        if not accepted_public_results or public_results_consent_version != required_public:
            return jsonify({"message": "You must accept the latest public results consent."}), 400

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        if not user:
            return jsonify({"message": "Tilmeld dig først."}), 404
        doc_id = user.id

        # Consents only: registration.status is set by /signup, which checks the requirements.
        updates = {
            "updatedAt": firestore.SERVER_TIMESTAMP,
            "registration": {
                "dataPolicy": {"version": data_policy_version, "acceptedAt": firestore.SERVER_TIMESTAMP},
                "publicResultsConsent": {
                    "version": public_results_consent_version,
                    "acceptedAt": firestore.SERVER_TIMESTAMP,
                },
            },
        }
        updates = with_schema_version(updates)
        log_schema_issues(logger, f"users/{doc_id} (consents)", validate_user_doc(updates, partial=True))

        db.collection("users").document(str(doc_id)).set(updates, merge=True)
        return jsonify({"message": "Consents updated"}), 200
    except Exception as e:
        logger.error("Consents Error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/welcome-seen", methods=["POST"])
def set_welcome_seen():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        payload = with_schema_version({"welcomeSeen": True})
        if not user:
            log_schema_issues(logger, f"users/{uid} (welcomeSeen)", validate_user_doc(payload, partial=True))
            db.collection("users").document(uid).set(payload, merge=True)
        else:
            log_schema_issues(logger, f"users/{user.id} (welcomeSeen)", validate_user_doc(payload, partial=True))
            db.collection("users").document(str(user.id)).set(payload, merge=True)

        return jsonify({"message": "Updated"}), 200
    except Exception as e:
        logger.error("Welcome-seen Error: %s", e)
        return jsonify({"message": str(e)}), 500


def _serialize_optional_timestamp(value) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _normalize_verification_doc(data: dict) -> dict:
    """Ensure verification timestamps are comparable ISO strings in API responses."""
    out = dict(data)
    if "verifiedAt" in out:
        out["verifiedAt"] = _serialize_optional_timestamp(out.get("verifiedAt"))
    if "swVerifiedAt" in out:
        out["swVerifiedAt"] = _serialize_optional_timestamp(out.get("swVerifiedAt"))
    if "gwVerifiedAt" in out:
        out["gwVerifiedAt"] = _serialize_optional_timestamp(out.get("gwVerifiedAt"))
    return out


def _notification_state_payload(user, uid: str) -> dict:
    """Build notification-state JSON for the authenticated user."""
    latest_published_post_id = _latest_published_post_id()
    latest_dr_failed_at = None
    latest_sw_flagged_at = None
    latest_gw_flagged_at = None
    dr_report_seen_at = None
    sw_report_seen_at = None
    gw_report_seen_at = None
    last_read_news_post_id = None
    trainer_requires_dr = False

    doc_id = str(user.id) if user else uid
    user_doc = db.collection("users").document(doc_id).get()
    user_data = user_doc.to_dict() if user_doc.exists else {}

    last_read_news_post_id = user_data.get("lastReadNewsPostId")
    dr_report_seen_at = _serialize_optional_timestamp(user_data.get("drReportSeenAt"))
    sw_report_seen_at = _serialize_optional_timestamp(user_data.get("swReportSeenAt"))
    gw_report_seen_at = _serialize_optional_timestamp(user_data.get("gwReportSeenAt"))

    trainer_name = ((user_data.get("equipment") or {}).get("trainer") or "") if user_data else ""
    if not trainer_name and user:
        trainer_name = user.trainer or ""
    trainer_requires_dr = _trainer_requires_dual_recording(trainer_name)

    if user and user.zwift_id:
        zwift_id = str(user.zwift_id)
        # TODO(perf): Denormalize latestDrFailedAt / latestSwFlaggedAt / latestGwFlaggedAt
        # onto the user doc from dual_recording/runner.py + persistence.py when a doc
        # transitions to status='failed' or stickyWatts/ghostWatts.suspicious=true. The
        # current collection_group scan is bounded by per-user verification
        # count and is fine while seasons are short, but it grows linearly with
        # historical races. Revisit if Firestore read cost becomes visible or
        # this endpoint's p95 latency grows. A one-shot backfill script can
        # seed the user fields from existing dr_verifications when migrating.
        all_verifications = [
            d.to_dict() or {}
            for d in db.collection_group("dr_verifications").where("zwiftId", "==", zwift_id).stream()
        ]

        failed_at = [
            _serialize_optional_timestamp(v.get("verifiedAt"))
            for v in all_verifications
            if v.get("status") == "failed"
        ]
        failed_at = [t for t in failed_at if t]
        if failed_at:
            latest_dr_failed_at = max(failed_at)

        sw_timestamps = [_sw_flagged_timestamp(v) for v in all_verifications]
        sw_timestamps = [
            _serialize_optional_timestamp(t) for t in sw_timestamps if t
        ]
        if sw_timestamps:
            latest_sw_flagged_at = max(sw_timestamps)

        gw_timestamps = [_gw_flagged_timestamp(v) for v in all_verifications]
        gw_timestamps = [
            _serialize_optional_timestamp(t) for t in gw_timestamps if t
        ]
        if gw_timestamps:
            latest_gw_flagged_at = max(gw_timestamps)

    return {
        "latestDrFailedAt": latest_dr_failed_at,
        "drReportSeenAt": dr_report_seen_at,
        "latestSwFlaggedAt": latest_sw_flagged_at,
        "swReportSeenAt": sw_report_seen_at,
        "latestGwFlaggedAt": latest_gw_flagged_at,
        "gwReportSeenAt": gw_report_seen_at,
        "latestPublishedPostId": latest_published_post_id,
        "lastReadNewsPostId": last_read_news_post_id,
        "trainerRequiresDualRecording": trainer_requires_dr,
    }


@users_bp.route("/profile/notification-state", methods=["GET"])
def get_notification_state():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        return jsonify(_notification_state_payload(user, uid)), 200
    except Exception as e:
        logger.error("Notification state error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/profile/notices/<notice_id>/dismiss", methods=["POST"])
def dismiss_profile_notice(notice_id: str):
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        if not db:
            return jsonify({"message": "Database not available"}), 500
        user = UserService.get_user_by_auth_uid(decoded_token["uid"])
        if not user:
            return jsonify({"message": "User profile not found"}), 404
        from services.notices import NoticeError, dismiss_notice

        try:
            dismiss_notice(db, str(user.id), str(user.zwift_id or user.id), notice_id)
        except NoticeError as e:
            return jsonify({"message": e.message}), e.status_code
        return jsonify({"ok": True}), 200
    except Exception as e:
        logger.error("dismiss_profile_notice error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/profile/news-read", methods=["POST"])
def mark_news_read():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        body, err = parse_body(MarkNewsReadRequest, request.get_json(silent=True) or {})
        if err:
            return err

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        doc_id = str(user.id) if user else uid
        payload = with_schema_version({"lastReadNewsPostId": body.postId})
        log_schema_issues(logger, f"users/{doc_id} (news-read)", validate_user_doc(payload, partial=True))
        db.collection("users").document(doc_id).set(payload, merge=True)
        return jsonify({"ok": True}), 200
    except Exception as e:
        logger.error("mark_news_read error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/profile/dr-report-seen", methods=["POST"])
def mark_dr_report_seen():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        doc_id = str(user.id) if user else uid
        payload = with_schema_version({"drReportSeenAt": firestore.SERVER_TIMESTAMP})
        log_schema_issues(logger, f"users/{doc_id} (dr-report-seen)", validate_user_doc(payload, partial=True))
        db.collection("users").document(doc_id).set(payload, merge=True)
        return jsonify({"ok": True}), 200
    except Exception as e:
        logger.error("mark_dr_report_seen error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/profile/sw-report-seen", methods=["POST"])
def mark_sw_report_seen():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        doc_id = str(user.id) if user else uid
        payload = with_schema_version({"swReportSeenAt": firestore.SERVER_TIMESTAMP})
        log_schema_issues(logger, f"users/{doc_id} (sw-report-seen)", validate_user_doc(payload, partial=True))
        db.collection("users").document(doc_id).set(payload, merge=True)
        return jsonify({"ok": True}), 200
    except Exception as e:
        logger.error("mark_sw_report_seen error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/profile/gw-report-seen", methods=["POST"])
def mark_gw_report_seen():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        doc_id = str(user.id) if user else uid
        payload = with_schema_version({"gwReportSeenAt": firestore.SERVER_TIMESTAMP})
        log_schema_issues(logger, f"users/{doc_id} (gw-report-seen)", validate_user_doc(payload, partial=True))
        db.collection("users").document(doc_id).set(payload, merge=True)
        return jsonify({"ok": True}), 200
    except Exception as e:
        logger.error("mark_gw_report_seen error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/profile/dual-recording-opt-in", methods=["POST"])
def set_dual_recording_opt_in():
    try:
        decoded_token = verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    uid = decoded_token["uid"]
    if not db:
        return jsonify({"message": "Database not available"}), 500

    body, err = parse_body(DualRecordingOptInRequest, request.get_json(silent=True) or {})
    if err:
        return err

    user = UserService.get_user_by_auth_uid(uid)
    if not user or not user.is_registered:
        return jsonify({"message": "User not registered"}), 403

    payload = with_schema_version({"dualRecordingOptIn": bool(body.enabled)})
    log_schema_issues(logger, f"users/{user.id} (dual-recording-opt-in)", validate_user_doc(payload, partial=True))
    db.collection("users").document(str(user.id)).set(payload, merge=True)
    return jsonify({"ok": True, "dualRecordingOptIn": bool(body.enabled)}), 200


_DR_SUMMARY_KEEP = (
    "zwiftId",
    "raceId",
    "status",
    "passed",
    "verifiedAt",
    "swVerifiedAt",
    "gwVerifiedAt",
    "failingMetrics",
    "stickyWatts",
    "ghostWatts",
    "trainerName",
    "source",
    "recordingSource",
    "trainerRecording",
    "activityId",
    "stravaActivityId",
    "comparison",
)


def _parse_dr_doc_path(path: str) -> tuple[str | None, str | None]:
    parts = [p for p in str(path or "").split("/") if p]
    if len(parts) >= 6 and parts[0] == "archives" and parts[2] == "races":
        return parts[1], parts[3]
    if len(parts) >= 4 and parts[0] == "races":
        return None, parts[1]
    return None, None


def _dedupe_profile_dr_rows(rows: list[dict]) -> dict[tuple[str, str], dict]:
    deduped: dict[tuple[str, str], dict] = {}
    for row in rows:
        race_id = str(row.get("raceId") or "").strip()
        if not race_id:
            continue
        archive_id = str(row.get("archiveId") or "").strip()
        key = (archive_id, race_id)
        existing = deduped.get(key)
        if existing is None:
            deduped[key] = row
            continue
        if not archive_id and existing.get("archiveId"):
            deduped[key] = row
        elif (row.get("verifiedAt") or "") > (existing.get("verifiedAt") or ""):
            deduped[key] = row
    return deduped


def _assemble_profile_dr_verifications(docs, db) -> list[dict]:
    rows = [_profile_dr_summary(d) for d in docs]
    rows.sort(key=lambda v: v.get("verifiedAt") or "", reverse=True)
    deduped = _dedupe_profile_dr_rows(rows)

    live_ids = {rid for aid, rid in deduped if not aid}
    archive_pairs = {(aid, rid) for aid, rid in deduped if aid}
    live_names: dict[str, str] = {}
    for rid in live_ids:
        race_doc = db.collection("races").document(rid).get()
        if race_doc.exists:
            live_names[rid] = str((race_doc.to_dict() or {}).get("name") or rid)
    archive_names: dict[tuple[str, str], str] = {}
    season_names: dict[str, str] = {}
    for aid, rid in archive_pairs:
        if aid not in season_names:
            adoc = db.collection("archives").document(aid).get()
            season_names[aid] = str((adoc.to_dict() or {}).get("name") or "") if adoc.exists else ""
        rdoc = db.collection("archives").document(aid).collection("races").document(rid).get()
        if rdoc.exists:
            archive_names[(aid, rid)] = str((rdoc.to_dict() or {}).get("name") or rid)

    verifications = []
    for (aid, rid), row in deduped.items():
        if aid:
            row["raceName"] = archive_names.get((aid, rid), rid)
            if season_names.get(aid):
                row["archiveName"] = season_names[aid]
        else:
            row["raceName"] = live_names.get(rid, rid)
        verifications.append(row)
    verifications.sort(key=lambda v: v.get("verifiedAt") or "", reverse=True)
    return verifications


def _profile_dr_summary(snap) -> dict:
    data = snap.to_dict() or {}
    out = {key: data.get(key) for key in _DR_SUMMARY_KEEP if key in data}
    out = _normalize_verification_doc(out)
    ref = getattr(snap, "reference", None)
    path = str(getattr(ref, "path", "") or "")
    archive_id, path_race_id = _parse_dr_doc_path(path)
    if path_race_id:
        out["raceId"] = str(out.get("raceId") or path_race_id)
    if archive_id:
        out["archiveId"] = archive_id
    out["zwiftId"] = str(out.get("zwiftId") or getattr(snap, "id", "") or "")
    return out


@users_bp.route("/profile/dr-verifications", methods=["GET"])
def get_profile_dr_verifications():
    try:
        try:
            decoded_token = verify_user_token(request)
        except AuthzError as e:
            return jsonify({"message": e.message}), e.status_code
        uid = decoded_token["uid"]

        if not db:
            return jsonify({"message": "Database not available"}), 500

        user = UserService.get_user_by_auth_uid(uid)
        if not user or not user.zwift_id:
            return jsonify({"verifications": []}), 200

        zwift_id = str(user.zwift_id)
        docs = list(
            db.collection_group("dr_verifications").where("zwiftId", "==", zwift_id).stream()
        )
        verifications = _assemble_profile_dr_verifications(docs, db)
        return jsonify({"verifications": verifications}), 200
    except Exception as e:
        logger.error("get_profile_dr_verifications error: %s", e)
        return jsonify({"message": str(e)}), 500


@users_bp.route("/category/select", methods=["POST"])
def select_category():
    """Allow fully registered rider to self-select liga category."""
    try:
        decoded_token = verify_user_token(request)
    except AuthzError as e:
        return jsonify({"message": e.message}), e.status_code

    uid = decoded_token["uid"]
    if not db:
        return jsonify({"message": "Database not available"}), 500

    user = UserService.get_user_by_auth_uid(uid)
    if not user or not user.is_registered:
        return jsonify({"message": "User not registered"}), 403

    body, err = parse_body(SelectCategoryRequest, request.get_json(silent=True) or {})
    if err:
        return err
    chosen = body.category.strip()

    settings = _load_liga_settings(db)
    cat_defs = settings.get("categories")
    if cat_defs and isinstance(cat_defs, list) and len(cat_defs) >= 2:
        try:
            cat_tuples = cats_from_defs(cat_defs)
        except Exception:
            cat_tuples = None
    else:
        cat_tuples = None
    cats = cat_tuples or ZR_CATEGORIES
    cat_names = [name for name, _, _ in cats]
    if chosen not in cat_names:
        return jsonify({"message": f"Unknown category: {chosen}"}), 400

    existing_lc = user._data.get("ligaCategory") or {}
    if existing_lc.get("locked"):
        return jsonify({"message": "Din kategori er låst efter gennemført løb. Kontakt admin for at rykke op."}), 403

    auto = existing_lc.get("autoAssigned") or {}
    auto_cat = assignment_floor_category(existing_lc) or auto.get("category")

    def cat_index(name):
        try:
            return cat_names.index(name)
        except ValueError:
            return len(cat_names)

    if auto_cat and cat_index(chosen) > cat_index(auto_cat):
        return jsonify({"message": f"Du kan ikke vælge en lavere kategori end din auto-tildelte ({auto_cat})."}), 400

    doc_id = str(user.id)
    db.collection("users").document(doc_id).update(
        {
            "ligaCategory.selfSelected": {
                "category": chosen,
                "selfSelectedAt": firestore.SERVER_TIMESTAMP,
            }
        }
    )

    from services.race_signups import category_change_message, reroute_open_signups

    zwift_id = str(getattr(user, "zwift_id", None) or user._data.get("zwiftId") or doc_id)
    try:
        summary = reroute_open_signups(zwift_id, chosen)
    except Exception as exc:
        logger.exception("Pen reroute failed for %s: %s", zwift_id, exc)
        summary = {
            "moved": [],
            "kept": [],
            "failed": [{"raceId": "", "raceName": "kommende løb", "reason": str(exc)}],
        }

    return jsonify({
        "message": category_change_message(chosen, summary),
        "ligaCategory": chosen,
        "signupReroute": summary,
    }), 200

