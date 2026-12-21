from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from typing import Any

from services.zwift import ZwiftService
from services.zwift_game import ZwiftGameService
from services.results.leadin_segments import leadin_segment_ids
from services.results.race_scorer import RaceScorer
from services.results.constants import (
    CATEGORY_FILTER_ALL,
    FETCH_MODE_FINISHERS,
    FETCH_MODE_LIVE,
    RESULTS_PHASE_FINALIZED,
    RESULTS_PHASE_PROVISIONAL,
    RACE_STATUS_DNF,
    RACE_STATUS_WC,
)
from services.results.critical_power import resolve_critical_power
from services.results.errors import (
    ConfigurationError,
    EventInfoFetchError,
    FatalResultsError,
    RaceNotFoundError,
    ResultsProcessingError,
    StartTimeParseError,
)
from services.results.league_engine import LeagueEngine
from services.results.classification_standings import (
    apply_classification_standings,
    load_profile_catalogs,
)
from services.results.season_engine import SeasonEngine, season_mode_enabled
from services.results.special_races import (
    counting_events,
    counting_races_by_id,
    race_uses_velo2,
    signup_division_stale,
)
from services.special_divisions import SpecialDivisionContext
from services.results.stage_race_ops import (
    load_races_by_id,
    load_stage_races,
    maybe_auto_finalize_one_day,
    recompute_and_save_event_gc,
    stages_for_event,
)
from services.results.finish_audit import (
    STATUS_UNAVAILABLE,
    collect_derived_finishers,
    compare_derived_to_official,
)
from services.results.zwift_fetcher import ZwiftFetcher
from services.category_config import CategoryConfigResolver
from services.category_engine import (
    ZR_CATEGORIES,
    cats_from_defs,
    effective_liga_category_name,
)
from services.category_transfer import protected_zwift_ids, reapply_active_transfers
from services.schema_validation import (
    log_schema_issues,
    validate_league_standings_doc,
    validate_race_doc,
    with_schema_version,
)
from services.zwift_tokens import get_valid_access_token
from firebase_admin import firestore

from models import LeagueStandings, RaceConfig, RaceResults

logger = logging.getLogger('ResultsProcessor')


class ResultsProcessor:
    def __init__(self, db: Any, zwift_service: ZwiftService, game_service: ZwiftGameService) -> None:
        self.db = db
        self.zwift_fetcher = ZwiftFetcher(zwift_service)
        self.game = game_service
        self._rank_cats = ZR_CATEGORIES

    def process_race_results(
        self,
        race_id: str,
        fetch_mode: str = FETCH_MODE_FINISHERS,
        category_filter: str | None = None,
        results_phase: str = RESULTS_PHASE_FINALIZED,
        finalize_run_id: str | None = None,
    ) -> RaceResults:
        """
        Main entry point to process results for a given race ID (Firestore ID).
        fetch_mode: 'finishers' (default) or 'live'
        category_filter: string, e.g. 'A', 'B' or None/'All'
        """
        if not self.db:
            raise FatalResultsError("Database not available")

        normalized_phase = self._normalize_results_phase(results_phase)
        logger.info(
            "Processing results for race: %s (Mode: %s, Cat: %s, Phase: %s)",
            race_id,
            fetch_mode,
            category_filter,
            normalized_phase,
        )

        # 1. Fetch Race Config
        race_doc = self.db.collection('races').document(race_id).get()
        if not race_doc.exists:
            raise RaceNotFoundError(f"Race {race_id} not found", context={"race_id": race_id})

        race_data = race_doc.to_dict()

        # Determine Event Sources
        event_sources: list[dict[str, Any]] = []
        event_mode = race_data.get('eventMode', 'single')

        if event_mode == 'grouped':
            logger.info("Using raceGroups sources (grouped mode)")
            for group in race_data.get('raceGroups', []):
                category_config_map = {
                    str(c.get('category')).strip(): c
                    for c in group.get('categories', [])
                    if str(c.get('category', '')).strip()
                }
                event_sources.append({
                    'id': group.get('eventId'),
                    'secret': group.get('eventSecret', ''),
                    'customCategory': None,
                    'groupedMode': True,
                    'categoryConfigMap': category_config_map,
                    'sprints': group.get('sprints', []),
                    'segmentType': group.get('segmentType') or race_data.get('segmentType'),
                    'startTime': group.get('startTime') or race_data.get('date'),
                })
        else:
            event_config = race_data.get('eventConfiguration', [])
            if event_config and len(event_config) > 0:
                logger.info("Using eventConfiguration sources (multi mode)")
                for cfg in event_config:
                    event_sources.append({
                        'id': cfg.get('eventId'),
                        'subgroupId': cfg.get('subgroupId'),
                        'secret': cfg.get('eventSecret'),
                        'customCategory': cfg.get('customCategory'),
                        'sprints': cfg.get('sprints', []),
                        'segmentType': cfg.get('segmentType') or race_data.get('segmentType'),
                        'startTime': cfg.get('startTime') or race_data.get('date'),
                    })

        if not event_sources:
            raise ConfigurationError(
                "No Zwift Event ID(s) linked to this race",
                context={"race_id": race_id, "event_mode": race_data.get("eventMode")},
            )

        # 2. Fetch League Settings (Point Schemes)
        settings_doc = self.db.collection('league').document('settings').get()
        settings = settings_doc.to_dict() if settings_doc.exists else {}
        self._set_rank_cats_from_settings(settings)

        # Initialize Scorer
        scorer = RaceScorer(
            finish_points_scheme=settings.get('finishPoints', []),
            sprint_points_scheme=settings.get('sprintPoints', [])
        )

        # 3. Fetch Registered Participants
        users_ref = self.db.collection('users')
        users_docs = users_ref.stream()
        registered_riders: dict[str, Any] = {}
        for doc in users_docs:
            data = doc.to_dict()
            data['_docId'] = doc.id
            zid = data.get('zwiftId')
            zuid = data.get('zwiftUserId')
            conn_zwift = (data.get('connections') or {}).get('zwift') if isinstance(data.get('connections'), dict) else {}
            conn_user_id = (conn_zwift or {}).get('userId')

            reg = data.get('registration', {})
            is_registered = reg.get('status') == 'complete'
            if data.get('registrationComplete') is True or data.get('verified') is True:
                logger.warning(
                    "Deprecated registration fields found for user doc %s; canonical registration.status is required",
                    doc.id,
                )

            if zid and is_registered:
                registered_riders[str(zid)] = data
            if zuid and is_registered:
                registered_riders[str(zuid)] = data
            if conn_user_id and is_registered:
                registered_riders[str(conn_user_id)] = data

        logger.info(f"Found {len(registered_riders)} registered riders in database.")
        # vELO2 special events place riders by their vELO2 division, not the league one.
        self._division_velo2 = race_uses_velo2(race_data)
        self._special_ctx = (
            SpecialDivisionContext.for_race(self.db, race_data) if self._division_velo2 else None
        )
        signup_categories = self._load_signup_categories(race_id)

        # 4. Process Each Source
        all_results: RaceResults = race_data.get('results', {})
        if not all_results:
            all_results = {}

        processed_sources = 0
        failed_sources = 0
        collected_subgroup_ids: list[str] = []
        for source in event_sources:
            ok = self._process_event_source(
                source,
                race_data,
                registered_riders,
                scorer,
                all_results,
                fetch_mode,
                category_filter,
                normalized_phase,
                race_id,
                collected_subgroup_ids=collected_subgroup_ids,
                signup_categories=signup_categories,
            )
            if ok:
                processed_sources += 1
            else:
                failed_sources += 1

        if processed_sources == 0 and failed_sources > 0:
            raise FatalResultsError(
                "Unable to fetch Zwift event data for configured source(s). "
                "Verify Event IDs, Event Secret, and event availability.",
                context={"race_id": race_id},
            )

        finish_audit = None
        if fetch_mode == FETCH_MODE_FINISHERS:
            finish_audit = self._run_finish_audit(
                all_results,
                registered_riders,
                collected_subgroup_ids,
            )

        # 6–7. Persist scored results + standings / event GC
        return self._persist_scored_results(
            race_id,
            race_data,
            all_results,
            normalized_phase,
            finalize_run_id=finalize_run_id,
            finish_audit=finish_audit,
            registered_riders=registered_riders,
        )

    def ingest_prefetched_results(
        self,
        race_id: str,
        finishers_by_category: dict[str, list[dict[str, Any]]],
        segment_efforts_by_category: dict[str, dict[str | int, Any]] | None = None,
        results_phase: str = RESULTS_PHASE_FINALIZED,
        finalize_run_id: str | None = None,
    ) -> RaceResults:
        """
        Score ZwiftFetcher-shaped finishers + normalised segment efforts, then
        persist resultsPhase and refresh standings/GC via the same path as
        process_race_results (no Zwift fetch).
        """
        if not self.db:
            raise FatalResultsError("Database not available")

        normalized_phase = self._normalize_results_phase(results_phase)
        race_doc = self.db.collection('races').document(race_id).get()
        if not race_doc.exists:
            raise RaceNotFoundError(f"Race {race_id} not found", context={"race_id": race_id})

        race_data = race_doc.to_dict() or {}
        settings_doc = self.db.collection('league').document('settings').get()
        settings = settings_doc.to_dict() if settings_doc.exists else {}
        self._set_rank_cats_from_settings(settings)

        scorer = RaceScorer(
            finish_points_scheme=settings.get('finishPoints', []),
            sprint_points_scheme=settings.get('sprintPoints', []),
        )
        efforts_by_cat = segment_efforts_by_category or {}
        allow_dnf = normalized_phase == RESULTS_PHASE_PROVISIONAL
        all_results: RaceResults = {}

        for category, finishers in (finishers_by_category or {}).items():
            if not category:
                continue
            category_config = self._get_category_config(race_data, category)
            # Grouped races may leave per-category lists empty while sprints live
            # on the group — inherit those so seed/ingest can map segment efforts.
            if (
                not category_config.get('sprints')
                and str(race_data.get('eventMode') or '') == 'grouped'
            ):
                for group in race_data.get('raceGroups') or []:
                    group_sprints = group.get('sprints') or []
                    if group_sprints:
                        category_config = {
                            **category_config,
                            'sprints': group_sprints,
                            'segmentType': (
                                group.get('segmentType')
                                or category_config.get('segmentType')
                                or race_data.get('segmentType')
                            ),
                        }
                        break
            processed = scorer.calculate_results(
                list(finishers or []),
                category_config,
                efforts_by_cat.get(category) or {},
                allow_dnf_sprint_points=allow_dnf,
            )
            all_results[str(category)] = processed

        return self._persist_scored_results(
            race_id,
            race_data,
            all_results,
            normalized_phase,
            finalize_run_id=finalize_run_id,
            registered_riders=self._load_registered_riders(),
        )

    def _persist_scored_results(
        self,
        race_id: str,
        race_data: dict[str, Any],
        all_results: RaceResults,
        results_phase: str,
        finalize_run_id: str | None = None,
        finish_audit: dict[str, Any] | None = None,
        registered_riders: dict[str, Any] | None = None,
    ) -> RaceResults:
        """Write scored results + phase timestamps, then refresh standings/GC."""
        riders_map = registered_riders if registered_riders is not None else self._load_registered_riders()
        if riders_map:
            for riders in (all_results or {}).values():
                if isinstance(riders, list):
                    self._stamp_rider_clubs(riders, riders_map)
        all_results = reapply_active_transfers(self.db, race_id, all_results)
        normalized_phase = self._normalize_results_phase(results_phase)
        now = datetime.now(timezone.utc)
        race_update = with_schema_version({
            'results': all_results,
            'resultsUpdatedAt': now,
            'resultsPhase': normalized_phase,
        })
        if finish_audit is not None:
            race_update['finishAudit'] = finish_audit
        if normalized_phase == RESULTS_PHASE_PROVISIONAL:
            race_update['provisionalUpdatedAt'] = now
        if normalized_phase == RESULTS_PHASE_FINALIZED:
            race_update['finalizedAt'] = now
            if finalize_run_id:
                race_update['finalizeRunId'] = str(finalize_run_id)
        log_schema_issues(logger, f"races/{race_id} (results processing)", validate_race_doc(race_update, partial=True))
        self.db.collection('races').document(race_id).update(race_update)

        # Keep override race_data in sync with what we just wrote so standings /
        # one-day auto-finalize see the new resultsPhase (not a stale in-memory doc).
        race_data['results'] = all_results
        race_data['resultsPhase'] = normalized_phase
        race_data['resultsUpdatedAt'] = now
        if finish_audit is not None:
            race_data['finishAudit'] = finish_audit
        if normalized_phase == RESULTS_PHASE_PROVISIONAL:
            race_data['provisionalUpdatedAt'] = now
        if normalized_phase == RESULTS_PHASE_FINALIZED:
            race_data['finalizedAt'] = now
            if finalize_run_id:
                race_data['finalizeRunId'] = str(finalize_run_id)
        try:
            self.save_league_standings(override_race_id=race_id, override_race_data=race_data)
        except Exception as e:
            logger.error(f"Error updating league standings: {e}")

        return all_results

    def save_league_standings(
        self,
        override_race_id: str | None = None,
        override_race_data: dict[str, Any] | None = None,
    ) -> LeagueStandings:
        standings = self.calculate_league_standings(override_race_id, override_race_data)
        standings_payload = with_schema_version({
            'standings': standings,
            'updatedAt': firestore.SERVER_TIMESTAMP
        })
        log_schema_issues(logger, "league/standings (save)", validate_league_standings_doc(standings_payload))
        self.db.collection('league').document('standings').set(standings_payload, merge=True)
        logger.info("Updated league standings document.")
        return standings

    def recalculate_race_points(self, race_id: str, *, require_standings: bool = False) -> RaceResults:
        """
        Recalculates points for an existing race using league scoring settings.
        Works on the stored results only: nothing is fetched from Zwift and the
        results phase is kept.

        require_standings: raise when the standings could not be saved, instead
                           of only logging it.
        """
        if not self.db:
            raise FatalResultsError("Database not available")

        logger.info(f"Recalculating points for race: {race_id}")

        race_doc = self.db.collection('races').document(race_id).get()
        if not race_doc.exists:
            raise RaceNotFoundError(f"Race {race_id} not found", context={"race_id": race_id})

        race_data = race_doc.to_dict()
        results = reapply_active_transfers(self.db, race_id, race_data.get('results', {}))

        if not results:
            logger.info("  No results to recalculate")
            return results

        settings_doc = self.db.collection('league').document('settings').get()
        settings = settings_doc.to_dict() if settings_doc.exists else {}

        scorer = RaceScorer(
            finish_points_scheme=settings.get('finishPoints', []),
            sprint_points_scheme=settings.get('sprintPoints', [])
        )

        updated_results: RaceResults = {}
        # During a race, riders without a finish time keep their sprint data and points.
        is_provisional = str(race_data.get('resultsPhase') or '').lower() == RESULTS_PHASE_PROVISIONAL

        for category, riders in results.items():
            logger.info(f"  Processing category {category} ({len(riders)} riders)")
            category_config = self._get_category_config(race_data, category)
            updated_riders = scorer.calculate_results(
                riders,
                category_config,
                segment_efforts_map=None,
                allow_dnf_sprint_points=is_provisional,
            )
            updated_results[category] = updated_riders

        race_update = with_schema_version({
            'results': updated_results,
            'resultsUpdatedAt': datetime.now()
        })
        log_schema_issues(logger, f"races/{race_id} (recalculate)", validate_race_doc(race_update, partial=True))
        self.db.collection('races').document(race_id).update(race_update)

        race_data['results'] = updated_results
        try:
            self.save_league_standings(override_race_id=race_id, override_race_data=race_data)
        except Exception as e:
            logger.error(f"Error updating league standings: {e}")
            if require_standings:
                raise ResultsProcessingError(
                    "Race points were recalculated, but the standings could not be updated. Try again.",
                    context={"race_id": race_id},
                ) from e

        logger.info(f"  Recalculation complete for {len(updated_results)} categories")
        return updated_results

    def calculate_league_standings(
        self,
        override_race_id: str | None = None,
        override_race_data: dict[str, Any] | None = None,
    ) -> LeagueStandings:
        """
        Season mode: prestige standings via SeasonEngine (finalize-gated).
        Legacy mode: flat LeagueEngine over all races.
        Also refreshes event GC for the override race's parent event when present.
        """
        if not self.db:
            return {}

        try:
            settings_doc = self.db.collection('league').document('settings').get()
            settings = settings_doc.to_dict() if settings_doc.exists else {}
        except Exception as e:
            logger.error(f"Error fetching settings: {e}")
            settings = {}

        try:
            races_by_id = load_races_by_id(
                self.db,
                override_race_id=override_race_id,
                override_race_data=override_race_data,
            )
            stage_races = load_stage_races(self.db)
        except Exception as e:
            logger.error(f"Error fetching races/stageRaces: {e}")
            return {}

        # When a linked stage updates, refresh that event's GC (+ one-day auto-finalize).
        if override_race_id:
            linked = str((races_by_id.get(override_race_id) or {}).get('stageRaceId') or '')
            if linked:
                event = next((e for e in stage_races if str(e.get('id')) == linked), None)
                if event is None:
                    try:
                        doc = self.db.collection('stageRaces').document(linked).get()
                        if doc.exists:
                            event = {**(doc.to_dict() or {}), 'id': linked}
                            stage_races.append(event)
                    except Exception as e:
                        logger.error(f"Error loading stageRace {linked}: {e}")
                if event is not None:
                    try:
                        recompute_and_save_event_gc(self.db, event, races_by_id, settings)
                        stages = stages_for_event(races_by_id, linked)
                        updated = maybe_auto_finalize_one_day(self.db, event, stages)
                        for i, e in enumerate(stage_races):
                            if str(e.get('id')) == linked:
                                stage_races[i] = updated
                                break
                    except Exception as e:
                        logger.error(f"Error updating event GC for {linked}: {e}")

        # Special (non-counting) events keep their own GC above but never feed the season.
        season_events = counting_events(stage_races)
        season_races = counting_races_by_id(races_by_id)

        season_mode = season_mode_enabled(settings, len(season_events))
        if season_mode:
            standings = SeasonEngine(settings).calculate_standings(season_events, season_races)
        else:
            races_data = list(season_races.values())
            engine = LeagueEngine(settings)
            override_counts = override_race_id in season_races
            standings = engine.calculate_standings(
                races_data,
                override_race_id if override_counts else None,
                override_race_data if override_counts else None,
            )

        try:
            catalogs = load_profile_catalogs(self.db)
        except Exception as e:
            logger.error(f"Error loading route profiles for sprint/KOM standings: {e}")
            catalogs = []
        try:
            markers_by_id = self.game.jersey_markers()
        except Exception as e:
            logger.error(f"Error loading jersey markers for sprint/KOM standings: {e}")
            markers_by_id = {}
        return apply_classification_standings(
            standings,
            season_races,
            season_mode=season_mode,
            stage_race_ids={str(event.get("id") or "") for event in season_events},
            catalogs=catalogs,
            markers_by_id=markers_by_id,
        )

    def recalculate_season_standings(self) -> LeagueStandings:
        """Full season/legacy recompute without a race override (admin finalize paths)."""
        return self.save_league_standings()

    def _run_finish_audit(
        self,
        all_results: RaceResults,
        registered_riders: dict[str, Any],
        subgroup_ids: list[str],
    ) -> dict[str, Any]:
        """Compare derived finish times to official race-results. Never fails scoring."""
        official_entries: list[dict[str, Any]] = []
        fetch_errors: list[str] = []
        zwift = getattr(self.zwift_fetcher, "zwift", None)
        for subgroup_id in subgroup_ids:
            if zwift is None or not hasattr(zwift, "get_subgroup_race_results"):
                fetch_errors.append(f"{subgroup_id}: race-results client unavailable")
                continue
            try:
                payload = zwift.get_subgroup_race_results(subgroup_id)
                page = payload.get("entries") if isinstance(payload, dict) else None
                if isinstance(page, list):
                    official_entries.extend(page)
                else:
                    fetch_errors.append(f"{subgroup_id}: unexpected race-results payload")
            except Exception as exc:
                logger.warning(
                    "Finish audit could not fetch official race-results for subgroup %s: %s",
                    subgroup_id,
                    exc,
                )
                fetch_errors.append(f"{subgroup_id}: {exc}")

        audit = compare_derived_to_official(
            collect_derived_finishers(all_results),
            official_entries,
            registered_riders=registered_riders,
            fetch_errors=fetch_errors,
            subgroup_count=len(subgroup_ids),
        )
        audit["checkedAt"] = datetime.now(timezone.utc).isoformat()
        if audit.get("status") == STATUS_UNAVAILABLE:
            logger.warning("Finish audit unavailable: %s", audit.get("summary"))
        elif audit.get("status") == "mismatch":
            logger.warning("Finish audit mismatch: %s", audit.get("summary"))
        else:
            logger.info("Finish audit aligned: %s", audit.get("summary"))
        return audit

    def audit_stored_finish_times(self, race_id: str) -> dict[str, Any]:
        """Compare stored derived finish times to official race-results without rescoring."""
        if not self.db:
            raise FatalResultsError("Database not available")

        race_doc = self.db.collection('races').document(race_id).get()
        if not race_doc.exists:
            raise RaceNotFoundError(f"Race {race_id} not found", context={"race_id": race_id})

        race_data = race_doc.to_dict() or {}
        event_sources = self._event_sources_from_race(race_data)
        if not event_sources:
            raise ConfigurationError(
                "No Zwift Event ID(s) linked to this race",
                context={"race_id": race_id, "event_mode": race_data.get("eventMode")},
            )

        subgroup_ids: list[str] = []
        for source in event_sources:
            try:
                subgroups = self._resolve_subgroups_for_source(
                    source=source,
                    race_data=race_data,
                    event_id=source.get('id'),
                    event_secret=source.get('secret'),
                    direct_subgroup_id=source.get('subgroupId'),
                    custom_category=source.get('customCategory'),
                )
            except ResultsProcessingError as exc:
                logger.warning("Finish audit could not resolve subgroups for %s: %s", source.get('id'), exc)
                continue
            for subgroup in subgroups:
                sid = str(subgroup.get('id') or '').strip()
                if sid and sid not in subgroup_ids:
                    subgroup_ids.append(sid)

        registered_riders = self._load_registered_riders()
        finish_audit = self._run_finish_audit(
            race_data.get('results') or {},
            registered_riders,
            subgroup_ids,
        )
        self.db.collection('races').document(race_id).update({'finishAudit': finish_audit})
        return finish_audit

    def _event_sources_from_race(self, race_data: dict[str, Any]) -> list[dict[str, Any]]:
        event_sources: list[dict[str, Any]] = []
        event_mode = race_data.get('eventMode', 'single')
        if event_mode == 'grouped':
            for group in race_data.get('raceGroups', []) or []:
                category_config_map = {
                    str(c.get('category')).strip(): c
                    for c in group.get('categories', [])
                    if str(c.get('category', '')).strip()
                }
                event_sources.append({
                    'id': group.get('eventId'),
                    'secret': group.get('eventSecret', ''),
                    'customCategory': None,
                    'groupedMode': True,
                    'categoryConfigMap': category_config_map,
                    'sprints': group.get('sprints', []),
                    'segmentType': group.get('segmentType') or race_data.get('segmentType'),
                    'startTime': group.get('startTime') or race_data.get('date'),
                })
            return event_sources

        event_config = race_data.get('eventConfiguration', [])
        if event_config and len(event_config) > 0:
            for cfg in event_config:
                event_sources.append({
                    'id': cfg.get('eventId'),
                    'subgroupId': cfg.get('subgroupId'),
                    'secret': cfg.get('eventSecret'),
                    'customCategory': cfg.get('customCategory'),
                    'sprints': cfg.get('sprints', []),
                    'segmentType': cfg.get('segmentType') or race_data.get('segmentType'),
                    'startTime': cfg.get('startTime') or race_data.get('date'),
                })
        return event_sources

    def _load_registered_riders(self) -> dict[str, Any]:
        registered_riders: dict[str, Any] = {}
        for doc in self.db.collection('users').stream():
            data = doc.to_dict() or {}
            data['_docId'] = doc.id
            zid = data.get('zwiftId')
            zuid = data.get('zwiftUserId')
            conn_zwift = (data.get('connections') or {}).get('zwift') if isinstance(data.get('connections'), dict) else {}
            conn_user_id = (conn_zwift or {}).get('userId')
            reg = data.get('registration', {})
            is_registered = reg.get('status') == 'complete'
            if zid and is_registered:
                registered_riders[str(zid)] = data
            if zuid and is_registered:
                registered_riders[str(zuid)] = data
            if conn_user_id and is_registered:
                registered_riders[str(conn_user_id)] = data
        return registered_riders

    def _process_event_source(
        self,
        source: dict[str, Any],
        race_data: dict[str, Any],
        registered_riders: dict[str, Any],
        scorer: RaceScorer,
        all_results: RaceResults,
        fetch_mode: str,
        category_filter: str | None,
        results_phase: str,
        race_id: str,
        collected_subgroup_ids: list[str] | None = None,
        signup_categories: dict[str, str] | None = None,
    ) -> bool:
        event_id = source.get('id')
        direct_subgroup_id = source.get('subgroupId')
        event_secret = source['secret']
        custom_category = source['customCategory']
        category_config_map = source.get('categoryConfigMap', {})
        grouped_mode = bool(source.get('groupedMode'))
        configured_categories = list(category_config_map.keys()) if grouped_mode else []

        if not event_id and not direct_subgroup_id:
            return False

        logger.info(f"Processing Event Source: {event_id} (Target Cat: {custom_category or 'Auto'})")
        try:
            subgroups = self._resolve_subgroups_for_source(
                source=source,
                race_data=race_data,
                event_id=event_id,
                event_secret=event_secret,
                direct_subgroup_id=direct_subgroup_id,
                custom_category=custom_category,
            )
        except ResultsProcessingError as e:
            logger.error("Failed to resolve subgroups for event source %s: %s", event_id, e)
            return False

        logger.info(f"  Found {len(subgroups)} subgroups.")
        grouped_subgroup_category_map = self._build_grouped_subgroup_category_map(subgroups, configured_categories)

        custom_cat_finishers: list[Any] = []
        custom_cat_segment_efforts: dict[str | int, Any] = {}
        grouped_finishers_by_category: dict[str, list[Any]] = defaultdict(list)
        protected_transfer_ids = protected_zwift_ids(self.db, race_id)
        signup_categories = signup_categories or {}
        grouped_segment_efforts: dict[str | int, list[Any]] = {}
        grouped_sprints_union = self._merge_grouped_sprints(source)

        for subgroup in subgroups:
            category_label = subgroup['subgroupLabel']
            effective_category = custom_category if custom_category else category_label

            if not self._matches_category_filter(
                category_filter=category_filter,
                grouped_mode=grouped_mode,
                configured_categories=configured_categories,
                custom_category=custom_category,
                category_label=category_label,
            ):
                continue

            subgroup_id = subgroup['id']
            if collected_subgroup_ids is not None:
                sid = str(subgroup_id or "").strip()
                if sid and sid not in collected_subgroup_ids:
                    collected_subgroup_ids.append(sid)
            start_time_str = subgroup['eventSubgroupStart']
            subgroup_expected_category = grouped_subgroup_category_map.get(str(subgroup_id))

            try:
                start_time = self._parse_subgroup_start_time(start_time_str, race_data.get('date', ''))
            except StartTimeParseError as e:
                logger.error(f"Time parse error: {e}")
                continue

            # Determine Configs (must happen before segment-effort fetch so
            # sprint IDs are available for KOM/FAL scoring).
            category_sprints, category_segment_type = self._resolve_subgroup_category_config(
                source=source,
                grouped_mode=grouped_mode,
                grouped_sprints_union=grouped_sprints_union,
                custom_category=custom_category,
                category_label=category_label,
                category_config_map=category_config_map,
            )

            # Finish times come from official race-results. Segment-results
            # crossings are for the sprint ids stored on the race.
            all_crossings_raw = self._prefetch_subgroup_crossings_if_needed(
                subgroup_id=subgroup_id,
                event_secret=event_secret,
                fetch_mode=fetch_mode,
                category_sprints=category_sprints,
            )

            # Fetch Finishers using ZwiftFetcher
            finishers = self.zwift_fetcher.fetch_finishers(
                subgroup_id,
                event_secret,
                fetch_mode,
                registered_riders,
                route_segments=None,
                configured_sprints=category_sprints,
                subgroup_start_time=start_time,
                all_results_raw=all_crossings_raw,
            )
            self._stamp_rider_clubs(finishers, registered_riders)
            if results_phase == RESULTS_PHASE_FINALIZED:
                finishers = self._hydrate_activity_critical_power(
                    finishers=finishers,
                    registered_riders=registered_riders,
                )

            # Fetch Segment Efforts using ZwiftFetcher
            segment_efforts: dict[str | int, Any] = {}
            if fetch_mode in [FETCH_MODE_FINISHERS, FETCH_MODE_LIVE] and category_sprints:
                end_time = start_time + timedelta(hours=3)
                unique_segment_ids = set(s['id'] for s in category_sprints)
                segment_efforts = self.zwift_fetcher.fetch_segment_efforts(
                    unique_segment_ids,
                    start_time,
                    end_time,
                    subgroup_id=subgroup_id,
                    registered_riders=registered_riders,
                    all_results_raw=all_crossings_raw,
                )
                logger.info(
                    "    Segment fetch subgroup=%s requested_ids=%s returned_segments=%s",
                    subgroup_id,
                    len(unique_segment_ids),
                    len(segment_efforts),
                )
                if results_phase == RESULTS_PHASE_FINALIZED:
                    finishers = self._append_segment_starter_dnfs(
                        finishers=finishers,
                        segment_efforts=segment_efforts,
                        registered_riders=registered_riders,
                    )
                elif results_phase == RESULTS_PHASE_PROVISIONAL:
                    finishers = self._append_provisional_segment_starters(
                        finishers=finishers,
                        segment_efforts=segment_efforts,
                        registered_riders=registered_riders,
                    )
            self._stamp_rider_clubs(finishers, registered_riders)

            if grouped_mode:
                for seg_id, efforts in segment_efforts.items():
                    existing = grouped_segment_efforts.setdefault(seg_id, [])
                    if isinstance(efforts, list):
                        existing.extend(efforts)
                for finisher in finishers:
                    zid = str(finisher.get('zwiftId') or '').strip()
                    rider_doc = registered_riders.get(zid)
                    placed_category, placed_status = self._place_grouped_finisher(
                        zid=zid,
                        rider_doc=rider_doc,
                        signup_categories=signup_categories,
                        configured_categories=configured_categories,
                        subgroup_expected_category=subgroup_expected_category,
                        subgroup_label=category_label,
                        registered_riders=registered_riders,
                        protected=bool(zid and zid in protected_transfer_ids),
                    )
                    if not placed_category:
                        continue
                    row = finisher
                    if placed_status == RACE_STATUS_WC:
                        row = dict(finisher)
                        row['raceStatus'] = RACE_STATUS_WC
                    grouped_finishers_by_category[placed_category].append(row)
            elif custom_category:
                custom_cat_finishers.extend(finishers)
                custom_cat_segment_efforts.update(segment_efforts)
            else:
                category_config = self._get_category_config(race_data, effective_category)
                category_config['sprints'] = category_sprints
                category_config['segmentType'] = category_segment_type
                if category_config_map and category_label not in category_config_map:
                    logger.info(f"    Skipping category {category_label} (not in configured categories)")
                    continue

                processed_batch = scorer.calculate_results(
                    finishers,
                    category_config,
                    segment_efforts,
                    allow_dnf_sprint_points=(results_phase == RESULTS_PHASE_PROVISIONAL),
                )
                all_results[category_label] = processed_batch
                logger.info(f"    Saved {len(processed_batch)} results to {category_label}")

        if grouped_mode:
            for category_name in configured_categories:
                if category_filter and category_filter != CATEGORY_FILTER_ALL and category_name != category_filter:
                    continue
                riders = self._dedupe_finishers(grouped_finishers_by_category.get(category_name, []))
                if not riders:
                    continue
                self._stamp_rider_clubs(riders, registered_riders)
                cat_config = self._get_category_config(race_data, category_name)
                processed_batch = scorer.calculate_results(
                    riders,
                    cat_config,
                    grouped_segment_efforts,
                    allow_dnf_sprint_points=(results_phase == RESULTS_PHASE_PROVISIONAL),
                )
                all_results[category_name] = processed_batch
                logger.info(f"    Saved {len(processed_batch)} grouped results to {category_name}")
        elif custom_category and custom_cat_finishers:
            cat_config = self._get_category_config(race_data, custom_category)
            cat_config['sprints'] = source.get('sprints', [])
            cat_config['segmentType'] = source.get('segmentType')

            processed_batch = scorer.calculate_results(
                custom_cat_finishers,
                cat_config,
                custom_cat_segment_efforts,
                allow_dnf_sprint_points=(results_phase == RESULTS_PHASE_PROVISIONAL),
            )
            all_results[custom_category] = processed_batch
            logger.info(f"    Saved {len(processed_batch)} merged results to {custom_category}")
        return True

    def _normalize_results_phase(self, results_phase: str | None) -> str:
        raw = str(results_phase or RESULTS_PHASE_FINALIZED).strip().lower()
        if raw in {RESULTS_PHASE_PROVISIONAL, RESULTS_PHASE_FINALIZED}:
            return raw
        raise ResultsProcessingError(
            "Invalid results phase",
            context={"results_phase": results_phase},
        )

    def _resolve_subgroups_for_source(
        self,
        source: dict[str, Any],
        race_data: dict[str, Any],
        event_id: str | None,
        event_secret: str | None,
        direct_subgroup_id: str | None,
        custom_category: str | None,
    ) -> list[dict[str, Any]]:
        if direct_subgroup_id:
            return [{
                "id": direct_subgroup_id,
                "eventName": race_data.get("name", ""),
                "subgroupLabel": custom_category or "All",
                "routeId": race_data.get("routeId"),
                "laps": race_data.get("laps"),
                "eventSubgroupStart": source.get("startTime") or race_data.get("date"),
            }]

        try:
            event_info = self.zwift_fetcher.get_event_info(event_id, event_secret)
        except Exception as e:
            raise EventInfoFetchError(
                f"Failed to fetch event info for {event_id}: {e}",
                context={
                    "event_id": event_id,
                    "has_event_secret": bool(event_secret),
                    "custom_category": custom_category,
                },
            ) from e

        subgroups = self.zwift_fetcher.extract_subgroups(event_info)
        # If this source targets one custom category but subgroupId was not
        # persisted yet, restrict to the matching subgroup label when present.
        if custom_category:
            wanted = str(custom_category).strip().upper()
            matched = [
                sg for sg in subgroups
                if str(sg.get("subgroupLabel") or "").strip().upper() == wanted
            ]
            if matched:
                subgroups = matched
        return subgroups

    def _matches_category_filter(
        self,
        category_filter: str | None,
        grouped_mode: bool,
        configured_categories: list[str],
        custom_category: str | None,
        category_label: str,
    ) -> bool:
        if not category_filter or category_filter == CATEGORY_FILTER_ALL:
            return True
        if grouped_mode:
            return category_filter in configured_categories
        if custom_category:
            return category_filter == custom_category
        return category_label == category_filter

    def _parse_subgroup_start_time(
        self,
        start_time_value: datetime | str | None,
        fallback_race_date: str,
    ) -> datetime:
        try:
            if isinstance(start_time_value, datetime):
                return start_time_value

            raw = str(start_time_value or "")
            if raw.endswith("Z"):
                try:
                    return datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError:
                    clean_time = raw.replace('Z', '+0000')
                    return datetime.strptime(clean_time, '%Y-%m-%dT%H:%M:%S.%f%z')
            if "T" in raw:
                dt_format = '%Y-%m-%dT%H:%M:%S' if len(raw) >= 19 else '%Y-%m-%dT%H:%M'
                return datetime.strptime(raw[:19], dt_format)
            return datetime.strptime(fallback_race_date, '%Y-%m-%d')
        except Exception as e:
            raise StartTimeParseError(
                f"Could not parse subgroup start time '{start_time_value}'",
                context={
                    "start_time_value": start_time_value,
                    "fallback_race_date": fallback_race_date,
                },
            ) from e

    def _resolve_subgroup_category_config(
        self,
        source: dict[str, Any],
        grouped_mode: bool,
        grouped_sprints_union: list[dict[str, Any]],
        custom_category: str | None,
        category_label: str,
        category_config_map: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], Any]:
        category_sprints = source.get('sprints', [])
        category_segment_type = source.get('segmentType')
        if grouped_mode:
            category_sprints = grouped_sprints_union

        if not custom_category and category_label in category_config_map:
            cat_cfg = category_config_map[category_label]
            if cat_cfg.get('sprints'):
                category_sprints = cat_cfg['sprints']
                logger.info(f"    Using per-category sprints for {category_label}: {len(category_sprints)} sprints")
            if cat_cfg.get('segmentType'):
                category_segment_type = cat_cfg['segmentType']
        return category_sprints, category_segment_type

    def _prefetch_subgroup_crossings_if_needed(
        self,
        subgroup_id: str,
        event_secret: str,
        fetch_mode: str,
        category_sprints: list[dict[str, Any]],
    ) -> list[dict[str, Any]] | None:
        should_prefetch_crossings = (
            fetch_mode == FETCH_MODE_FINISHERS
            or (fetch_mode == FETCH_MODE_LIVE and bool(category_sprints))
        )
        if not should_prefetch_crossings:
            return None
        return self.zwift_fetcher.fetch_subgroup_crossings(subgroup_id, event_secret)

    def _get_category_config(self, race_data: dict[str, Any], category: str) -> RaceConfig:
        """Build a RaceConfig for a category, delegating to CategoryConfigResolver."""
        config = CategoryConfigResolver.get_race_config(race_data, category)
        config['leadinSegmentIds'] = sorted(leadin_segment_ids(race_data.get('routeId')))
        return config

    def _merge_grouped_sprints(self, source: dict[str, Any]) -> list[dict[str, Any]]:
        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        for sprint in source.get('sprints', []) or []:
            key = str(sprint.get('key') or f"{sprint.get('id')}_{sprint.get('count', '')}")
            if key and key not in seen:
                merged.append(sprint)
                seen.add(key)
        for cfg in (source.get('categoryConfigMap') or {}).values():
            for sprint in cfg.get('sprints', []) or []:
                key = str(sprint.get('key') or f"{sprint.get('id')}_{sprint.get('count', '')}")
                if key and key not in seen:
                    merged.append(sprint)
                    seen.add(key)
        return merged

    def _load_signup_categories(self, race_id: str) -> dict[str, str]:
        """Division stored on this race's signup. That is the pen the result follows."""
        out: dict[str, str] = {}
        if not self.db or not race_id:
            return out
        try:
            docs = self.db.collection("races").document(race_id).collection("signups").stream()
        except Exception as exc:
            logger.warning("Could not load signups for race %s: %s", race_id, exc)
            return out
        try:
            iterator = iter(docs)
        except TypeError:
            return out
        for doc in iterator:
            data = doc.to_dict() if hasattr(doc, "to_dict") else None
            if not isinstance(data, dict):
                continue
            status = str(data.get("status") or "")
            if status not in {"registered", "pending"}:
                continue
            # Only trust a division taken under the race's current rating. League and vELO2
            # divisions share names ("3. Division"), so a signup from before the race joined
            # or left a vELO2 event would land riders in the wrong group.
            if signup_division_stale(data, velo2=getattr(self, "_division_velo2", False)):
                continue
            zid = str(data.get("zwiftId") or getattr(doc, "id", "") or "").strip()
            category = str(data.get("ligaCategory") or "").strip()
            if zid and category:
                out[zid] = category
        return out

    def _category_for_grouped_finisher(
        self,
        zid: str,
        rider_doc: dict[str, Any] | None,
        signup_categories: dict[str, str] | None,
        configured_categories: list[str],
    ) -> str | None:
        """Signup division wins over the live profile, so a pen that could not move still scores there."""
        configured_map = {
            str(c).strip().lower(): str(c).strip()
            for c in configured_categories
            if str(c).strip()
        }
        signup_category = str((signup_categories or {}).get(zid) or "").strip()
        if signup_category:
            matched = configured_map.get(signup_category.lower())
            if matched:
                return matched
        profile_category = self._effective_registered_category(rider_doc)
        if not profile_category:
            return None
        return configured_map.get(profile_category.strip().lower()) or profile_category

    def _place_grouped_finisher(
        self,
        *,
        zid: str,
        rider_doc: dict[str, Any] | None,
        signup_categories: dict[str, str] | None,
        configured_categories: list[str],
        subgroup_expected_category: str | None,
        subgroup_label: str | None,
        registered_riders: dict[str, Any],
        protected: bool,
    ) -> tuple[str | None, str | None]:
        """Return (division, WC or None). A matching signup pen is a normal result in that division."""
        if protected and subgroup_expected_category:
            return subgroup_expected_category, None
        registered_category = self._category_for_grouped_finisher(
            zid,
            rider_doc,
            signup_categories,
            configured_categories,
        )
        if (
            subgroup_expected_category
            and registered_category
            and subgroup_expected_category != registered_category
            and registered_category in configured_categories
        ):
            return registered_category, RACE_STATUS_WC
        if registered_category and registered_category in configured_categories:
            return registered_category, None
        mapped = self._resolve_grouped_category(
            {"zwiftId": zid},
            registered_riders,
            configured_categories,
            subgroup_label,
        )
        return mapped, None

    def _resolve_grouped_category(
        self,
        finisher: dict[str, Any],
        registered_riders: dict[str, Any],
        configured_categories: list[str],
        subgroup_label: str | None,
    ) -> str | None:
        if not configured_categories:
            return None
        configured_map = {str(c).strip().lower(): str(c).strip() for c in configured_categories if str(c).strip()}

        zid = str(finisher.get('zwiftId') or '').strip()
        rider_doc = registered_riders.get(zid)
        candidate = self._effective_registered_category(rider_doc)
        if candidate:
            matched = configured_map.get(str(candidate).strip().lower())
            if matched:
                return matched

        subgroup_name = str(subgroup_label or '').strip()
        matched_subgroup = configured_map.get(subgroup_name.lower())
        if matched_subgroup:
            return matched_subgroup
        return None

    def _build_grouped_subgroup_category_map(
        self,
        subgroups: list[dict[str, Any]],
        configured_categories: list[str],
    ) -> dict[str, str]:
        """
        Map subgroup IDs (typically labels A/B/C...) to configured grouped
        categories by order, so wrong-category participants can be detected.
        """
        if not subgroups or not configured_categories:
            return {}

        def _sort_key(sg: dict[str, Any]) -> tuple[int, str]:
            label = str(sg.get('subgroupLabel') or '').strip()
            if len(label) == 1 and label.isalpha():
                return (0, label.upper())
            return (1, label)

        ordered_subgroups = sorted(subgroups, key=_sort_key)
        out: dict[str, str] = {}
        for idx, sg in enumerate(ordered_subgroups):
            if idx >= len(configured_categories):
                break
            sid = str(sg.get('id') or '').strip()
            if sid:
                out[sid] = configured_categories[idx]
        return out

    def _effective_registered_category(self, rider_doc: dict[str, Any] | None) -> str | None:
        if not rider_doc:
            return None
        if getattr(self, '_division_velo2', False):
            ctx = getattr(self, '_special_ctx', None)
            return ctx.division_for(rider_doc) if ctx else None
        name = effective_liga_category_name(rider_doc.get('ligaCategory') or {}, self._rank_cats)
        return name or None

    def _set_rank_cats_from_settings(self, settings: dict[str, Any] | None) -> None:
        defs = (settings or {}).get('ligaCategories') or []
        if isinstance(defs, list) and len(defs) >= 2:
            try:
                self._rank_cats = cats_from_defs(defs)
                return
            except Exception:
                logger.warning("Could not parse ligaCategories for results ranking; using defaults")
        self._rank_cats = ZR_CATEGORIES

    def _club_from_profile(self, profile: dict[str, Any] | None) -> str:
        if not profile:
            return ''
        club = profile.get('club') or profile.get('team')
        if isinstance(club, dict):
            club = club.get('name') or club.get('club')
        if club is None:
            return ''
        return str(club).strip()

    def _stamp_rider_clubs(
        self,
        riders: list[dict[str, Any]],
        registered_riders: dict[str, Any],
    ) -> None:
        for rider in riders or []:
            zid = str(rider.get('zwiftId') or '').strip()
            profile = registered_riders.get(zid) if zid else None
            club = self._club_from_profile(profile)
            if club:
                rider['club'] = club

    def _dedupe_finishers(self, riders: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        for rider in riders:
            zid = str(rider.get('zwiftId') or '').strip()
            if not zid:
                continue
            existing = by_id.get(zid)
            if not existing:
                by_id[zid] = rider
                continue
            current_time = int(rider.get('finishTime') or 0)
            existing_time = int(existing.get('finishTime') or 0)
            # Keep the latest elapsed race time when duplicate entries exist
            # (e.g. multiple segment crossings for the same rider).
            if current_time > existing_time:
                by_id[zid] = rider
        return list(by_id.values())

    def _hydrate_activity_critical_power(
        self,
        finishers: list[dict[str, Any]],
        registered_riders: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if not finishers:
            return finishers

        token_cache: dict[str, str | None] = {}
        curve_cache: dict[str, dict[str, Any] | None] = {}
        hydrated = 0
        missing_activity = 0
        missing_token = 0

        for finisher in finishers:
            if resolve_critical_power(finisher.get('criticalP')):
                continue

            rider_id = str(finisher.get('zwiftId') or '').strip()
            activity_id = str(finisher.get('activityId') or '').strip()
            if not rider_id or not activity_id:
                missing_activity += 1
                continue

            rider_doc = registered_riders.get(rider_id) or {}
            user_doc_id = str(rider_doc.get('_docId') or '').strip()
            if not user_doc_id:
                continue

            if user_doc_id not in token_cache:
                token_cache[user_doc_id] = get_valid_access_token(
                    user_doc_id,
                    self.zwift_fetcher.zwift,
                )
            access_token = token_cache.get(user_doc_id)
            if not access_token:
                missing_token += 1
                continue

            if activity_id not in curve_cache:
                curve_cache[activity_id] = self.zwift_fetcher.zwift.get_best_power_curve_activity(
                    access_token,
                    activity_id,
                )
            activity_curve = curve_cache.get(activity_id)
            critical_power = resolve_critical_power(activity_curve)
            if critical_power:
                finisher['criticalP'] = critical_power
                hydrated += 1

        if hydrated or missing_activity or missing_token:
            logger.info(
                "Critical power hydration: hydrated=%s missing_activity=%s missing_token=%s",
                hydrated,
                missing_activity,
                missing_token,
            )

        return finishers

    def _append_segment_starter_dnfs(
        self,
        finishers: list[dict[str, Any]],
        segment_efforts: dict[str | int, Any],
        registered_riders: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """
        Ensure riders who started (have segment efforts) but never crossed finish
        still appear in results as DNF.
        """
        if not segment_efforts:
            return finishers

        out = list(finishers)
        existing_ids = {str(r.get('zwiftId') or '').strip() for r in out if str(r.get('zwiftId') or '').strip()}

        for efforts in segment_efforts.values():
            rows = efforts.get('results', []) if isinstance(efforts, dict) else efforts
            if not isinstance(rows, list):
                continue
            for entry in rows:
                if not isinstance(entry, dict):
                    continue
                raw_id = str(
                    entry.get('athleteId')
                    or entry.get('userId')
                    or entry.get('profileId')
                    or ''
                ).strip()
                if not raw_id:
                    continue

                profile = registered_riders.get(raw_id)
                if not profile:
                    continue
                canonical_id = str(profile.get('zwiftId') or raw_id).strip()
                if not canonical_id or canonical_id in existing_ids:
                    continue

                starter = {
                    'zwiftId': canonical_id,
                    'name': profile.get('name') or canonical_id,
                    'finishTime': 0,
                    'raceStatus': RACE_STATUS_DNF,
                    'flaggedCheating': False,
                    'flaggedSandbagging': False,
                    'criticalP': resolve_critical_power(None, profile),
                }
                club = self._club_from_profile(profile)
                if club:
                    starter['club'] = club
                out.append(starter)
                existing_ids.add(canonical_id)

        return out

    def _append_provisional_segment_starters(
        self,
        finishers: list[dict[str, Any]],
        segment_efforts: dict[str | int, Any],
        registered_riders: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """
        Include segment starters in provisional runs so sprint points can be
        calculated before any finish-line crossing exists.
        """
        if not segment_efforts:
            return finishers

        out = list(finishers)
        existing_ids = {str(r.get('zwiftId') or '').strip() for r in out if str(r.get('zwiftId') or '').strip()}

        for efforts in segment_efforts.values():
            rows = efforts.get('results', []) if isinstance(efforts, dict) else efforts
            if not isinstance(rows, list):
                continue
            for entry in rows:
                if not isinstance(entry, dict):
                    continue
                raw_id = str(entry.get('athleteId') or '').strip()
                if not raw_id:
                    continue
                profile = registered_riders.get(raw_id)
                if not profile:
                    continue
                canonical_id = str(profile.get('zwiftId') or raw_id).strip()
                if not canonical_id or canonical_id in existing_ids:
                    continue
                starter = {
                    'zwiftId': canonical_id,
                    'name': profile.get('name') or canonical_id,
                    'finishTime': 0,
                    'raceStatus': RACE_STATUS_DNF,
                    'flaggedCheating': False,
                    'flaggedSandbagging': False,
                    'criticalP': resolve_critical_power(None, profile),
                }
                club = self._club_from_profile(profile)
                if club:
                    starter['club'] = club
                out.append(starter)
                existing_ids.add(canonical_id)

        return out
