from __future__ import annotations

from collections import defaultdict
from typing import Any

from models import RaceConfig, RiderResult, SprintConfig
from services.category_transfer_logic import is_category_transfer
from services.results.constants import RACE_STATUS_DNF, RACE_STATUS_FIN, RACE_STATUS_WC, RACE_STATUS_XFER


class RaceScorer:
    def __init__(self, finish_points_scheme: list[int], sprint_points_scheme: list[int]) -> None:
        self.finish_points_scheme: list[int] = finish_points_scheme or []
        self.sprint_points_scheme: list[int] = sprint_points_scheme or []

    def calculate_results(
        self,
        riders: list[RiderResult],
        race_config: RaceConfig,
        segment_efforts_map: dict[str | int, Any] | None = None,
        allow_dnf_sprint_points: bool = False,
    ) -> list[RiderResult]:
        """
        Unified method to calculate points for a list of riders.

        riders: List of rider dictionaries. Must contain 'zwiftId', 'finishTime', 'name'.
                May already contain 'sprintData' (recalc mode) or not.

        race_config: Dict containing:
            - manualDQs, manualDeclassifications, manualExclusions (sets/lists of strings)
            - sprints (list of sprint configs)
            - segmentType ('sprint' or 'split')

        segment_efforts_map: (Optional) Raw segment results from Zwift { sprint_id: [entries...] }.
                             If provided, will process and populate 'sprintData' on riders.
        """
        manual_dqs = set(str(x) for x in race_config.get('manualDQs', []))
        manual_declass = set(str(x) for x in race_config.get('manualDeclassifications', []))
        manual_exclusions = set(str(x) for x in race_config.get('manualExclusions', []))

        # 1. Filter Exclusions
        active_riders = [r for r in riders if str(r.get('zwiftId')) not in manual_exclusions]

        # 2. Metadata & Classification
        valid_riders = []
        declass_riders = []
        transfer_riders = []
        dq_riders = []

        # Map for quick lookup
        rider_map = {str(r['zwiftId']): r for r in active_riders}

        for rider in active_riders:
            zid = str(rider.get('zwiftId'))

            # Reset calculation fields
            rider['disqualified'] = False
            rider['declassified'] = False
            rider['finishRank'] = 0
            rider['finishPoints'] = 0
            rider['sprintPoints'] = 0
            # Stored rows still hold the previous scoring; it is rebuilt from sprintData below.
            rider['sprintDetails'] = {}
            if 'sprintData' not in rider: rider['sprintData'] = {}

            if zid in manual_dqs:
                rider['disqualified'] = True
                rider['finishRank'] = 9999
                dq_riders.append(rider)
            elif is_category_transfer(rider):
                transfer_riders.append(rider)
            elif zid in manual_declass:
                rider['declassified'] = True
                declass_riders.append(rider)
            else:
                valid_riders.append(rider)

        # 3. Calculate Finish Points
        # Sort valid by time (0 = DNF, put at end)
        valid_riders.sort(key=lambda x: x.get('finishTime', 0) if x.get('finishTime', 0) > 0 else 999999999999)

        # Valid Riders
        for rank, rider in enumerate(valid_riders):
            if rider.get('finishTime', 0) > 0:
                points = self.finish_points_scheme[rank] if rank < len(self.finish_points_scheme) else 0
                rider['finishRank'] = rank + 1
                rider['finishPoints'] = points
            else:
                rider['finishRank'] = 0 # DNF
                rider['finishPoints'] = 0

        # Declassified Riders (Last Place Points)
        last_valid_rank = len([r for r in valid_riders if r.get('finishTime', 0) > 0])
        last_place_points = self.finish_points_scheme[last_valid_rank] if last_valid_rank < len(self.finish_points_scheme) else 0

        for rider in declass_riders:
            rider['finishRank'] = last_valid_rank + 1
            rider['finishPoints'] = last_place_points

        for rider in transfer_riders:
            rider['finishRank'] = last_valid_rank + 1
            rider['finishPoints'] = last_place_points
            rider['raceStatus'] = RACE_STATUS_XFER
            rider['categoryTransfer'] = True

        # 4. Process Sprint Data (If fresh data provided)
        if segment_efforts_map:
            self._map_segment_efforts(
                active_riders,
                segment_efforts_map,
                race_config.get('sprints', []),
                leadin_segment_ids=race_config.get('leadinSegmentIds') or [],
            )

        # 5. Calculate Sprint Points (using data on rider objects)
        self._calculate_sprint_points(
            active_riders,
            race_config,
            manual_dqs,
            manual_declass,
            allow_dnf_sprint_points=allow_dnf_sprint_points,
        )

        # DNF riders should be visible in results, but never earn points.
        # Also clear segment details so UI shows '-' across sprint/point columns.
        for rider in active_riders:
            if is_category_transfer(rider):
                rider['raceStatus'] = RACE_STATUS_XFER
                rider['categoryTransfer'] = True
                rider['sprintPoints'] = 0
                rider['sprintData'] = {}
                rider['sprintDetails'] = {}
                continue
            if rider.get('finishTime', 0) > 0:
                rider['raceStatus'] = str(rider.get('raceStatus') or RACE_STATUS_FIN)
                continue
            if str(rider.get('raceStatus') or '').upper() != RACE_STATUS_WC:
                rider['raceStatus'] = RACE_STATUS_DNF
            rider['finishRank'] = 0
            rider['finishPoints'] = 0
            if not allow_dnf_sprint_points:
                rider['sprintPoints'] = 0
                rider['sprintData'] = {}
                rider['sprintDetails'] = {}

        # 6. Sum Total & Final Sort
        for rider in active_riders:
            rider['totalPoints'] = rider.get('finishPoints', 0) + rider.get('sprintPoints', 0)

        def _sort_key(r: RiderResult) -> tuple[int, int]:
            # Sort by Total Points (Desc), then Finish Time (Asc)
            ft = r.get('finishTime', 0)
            ft_key = ft if ft > 0 else 999999999999
            return (r.get('totalPoints', 0), -ft_key)

        active_riders.sort(key=_sort_key, reverse=True)
        return active_riders

    def _map_segment_efforts(
        self,
        riders: list[RiderResult],
        segment_efforts_map: dict[str | int, Any],
        sprints_config: list[SprintConfig],
        leadin_segment_ids: list[str] | None = None,
    ) -> None:
        """
        Maps raw Zwift segment results to rider['sprintData'].
        Does ranking by time but does NOT award points yet.

        A segment that also finishes on the pen lead-in produces one extra
        crossing before the first race lap. That crossing is scored only when
        the setup includes it as lap 0, count 0. Race-lap counts stay 1, 2, 3…
        A setup that already numbers the lead-in as count 1 or higher (lap 0
        with a positive count) is left in that order.
        """
        if not segment_efforts_map or not sprints_config:
            return
        leadin_ids = {str(seg_id) for seg_id in (leadin_segment_ids or [])}

        # Official results may use UUID-style rider IDs. Keep IDs as strings.
        riders_by_id = {str(r['zwiftId']): r for r in riders if r.get('zwiftId')}
        participant_ids = set(riders_by_id.keys())

        # Group sprints by Zwift Segment ID for processing
        sprints_by_segment_id: dict[Any, list[SprintConfig]] = defaultdict(list)
        for s in sprints_config:
            sprints_by_segment_id[s['id']].append(s)

        def _count_value(value: Any) -> int | None:
            try:
                if value is None:
                    return None
                return int(value)
            except (TypeError, ValueError):
                return None

        for seg_id_raw, raw_results in segment_efforts_map.items():
            seg_id_str = str(seg_id_raw)
            seg_id_int = int(seg_id_str) if seg_id_str.isdigit() else None
            sprints_for_seg = (
                sprints_by_segment_id.get(seg_id_str)
                or (sprints_by_segment_id.get(seg_id_int) if seg_id_int is not None else None)
            )

            if not sprints_for_seg or not raw_results:
                continue

            # Filter results to only include our riders
            results_list = raw_results.get('results', []) if isinstance(raw_results, dict) else raw_results
            valid_entries = [
                e for e in results_list
                if str(e.get('athleteId')) in participant_ids
            ]

            # Group entries by athlete to handle multiple laps
            # Sort by worldTime (earliest first) to determine lap count
            entries_by_athlete: dict[str, list[Any]] = defaultdict(list)
            for entry in valid_entries:
                entries_by_athlete[str(entry['athleteId'])].append(entry)

            def _is_sequential_leadin(sprint: SprintConfig) -> bool:
                # Lap 0 with count 1+ is the road-walk numbering (Mayan Mash).
                return (
                    _count_value(sprint.get('lap')) == 0
                    and (_count_value(sprint.get('count')) or 0) >= 1
                )

            optional_leadin = next(
                (
                    s
                    for s in sprints_for_seg
                    if _count_value(s.get('lap')) == 0 and _count_value(s.get('count')) == 0
                ),
                None,
            )
            peel_leadin = seg_id_str in leadin_ids and not any(
                _is_sequential_leadin(s) for s in sprints_for_seg
            )

            def _store(athlete_id: str, entry: Any, matching_sprint: SprintConfig) -> None:
                sprint_key = matching_sprint.get('key') or f"{matching_sprint['id']}_{matching_sprint['count']}"
                rider = riders_by_id.get(athlete_id)
                if not rider:
                    return
                if 'sprintData' not in rider:
                    rider['sprintData'] = {}
                rider['sprintData'][sprint_key] = {
                    'time': int(entry.get('elapsed', 0)),
                    'worldTime': int(entry.get('worldTime', 0)),
                    'avgPower': int(entry.get('avgPower', 0)),
                }

            for athlete_id, entries in entries_by_athlete.items():
                entries.sort(key=lambda x: int(x.get('worldTime', 0)))
                # The lead-in pass is the earliest crossing. It is count 0 when
                # the setup asks for it, and it is never count 1.
                if peel_leadin and entries:
                    leadin_entry = entries[0]
                    entries = entries[1:]
                    if optional_leadin is not None:
                        _store(athlete_id, leadin_entry, optional_leadin)

                # Count 1 is the first race-lap pass.
                for i, entry in enumerate(entries):
                    count = i + 1
                    matching_sprint = next(
                        (
                            s
                            for s in sprints_for_seg
                            if _count_value(s.get('count')) == count
                        ),
                        None,
                    )
                    if matching_sprint:
                        _store(athlete_id, entry, matching_sprint)

    def _calculate_sprint_points(
        self,
        riders: list[RiderResult],
        race_config: RaceConfig,
        manual_dqs: set[str],
        manual_declass: set[str],
        allow_dnf_sprint_points: bool = False,
    ) -> None:
        """
        Award sprint/FAL points from rider sprintData.

        Ranking is first across the line (earliest worldTime), not fastest
        segment elapsed time.
        """
        # Determine segment types (sprint vs split)
        global_type = race_config.get('segmentType', 'sprint')
        sprint_type_map: dict[str, str] = {}
        for s in race_config.get('sprints', []):
            k = s.get('key') or f"{s['id']}_{s['count']}"
            sprint_type_map[k] = s.get('type') or global_type

        # Collect all sprint keys present in data
        all_keys: set[str] = set()
        for r in riders:
            if not r.get('sprintData'):
                continue
            if r.get('finishTime', 0) > 0 or allow_dnf_sprint_points:
                all_keys.update(r['sprintData'].keys())

        for key in all_keys:
            segment_type = sprint_type_map.get(key, global_type)
            is_split = segment_type == 'split'

            # 1. Collect Valid Efforts
            efforts: list[dict[str, Any]] = []
            for r in riders:
                if r.get('finishTime', 0) <= 0 and not allow_dnf_sprint_points:
                    continue
                data = r.get('sprintData', {}).get(key)
                if data:
                    efforts.append({
                        'zwiftId': str(r['zwiftId']),
                        'rider': r,
                        'time': data.get('time', 0),
                        'worldTime': data.get('worldTime', 0)
                    })

            # 2. Sort by first across the line (earliest worldTime), not fastest elapsed.
            efforts.sort(key=lambda x: x['worldTime'])

            # 3. Assign Ranks & Points with tie handling
            # Standard competition ranking: ties share same rank/points, next position is skipped
            # E.g., if points are [10,9,8,7] and first two tie: 10,10,8,7

            # First pass: filter to valid riders only and group by worldTime
            valid_efforts = []
            for effort in efforts:
                zid = effort['zwiftId']
                is_valid = (zid not in manual_dqs) and (zid not in manual_declass)
                if is_valid:
                    valid_efforts.append(effort)

            # Assign ranks and points with tie handling
            position = 0  # 0-based position in points scheme
            i = 0
            while i < len(valid_efforts):
                current_time = valid_efforts[i]['worldTime']

                # Find all riders with the same worldTime (ties)
                tie_group = [valid_efforts[i]]
                j = i + 1
                while j < len(valid_efforts) and valid_efforts[j]['worldTime'] == current_time:
                    tie_group.append(valid_efforts[j])
                    j += 1

                # All riders in tie group get the same rank (position + 1, 1-based)
                rank = position + 1

                # Get points for this position (if available and not a split)
                points = 0
                if not is_split and position < len(self.sprint_points_scheme):
                    points = self.sprint_points_scheme[position]

                # Assign to all riders in the tie group
                for effort in tie_group:
                    rider = effort['rider']
                    rider['sprintData'][key]['rank'] = rank

                    if is_split:
                        rider['sprintDetails'][key] = effort['worldTime']
                    else:
                        if points > 0:
                            rider['sprintDetails'][key] = points
                            rider['sprintPoints'] += points

                # Skip positions equal to the size of the tie group
                position += len(tie_group)
                i = j

            # Mark invalid riders (DQ/declassified) with rank 0
            for effort in efforts:
                zid = effort['zwiftId']
                is_valid = (zid not in manual_dqs) and (zid not in manual_declass)
                if not is_valid:
                    rider = effort['rider']
                    rider['sprintData'][key]['rank'] = 0
