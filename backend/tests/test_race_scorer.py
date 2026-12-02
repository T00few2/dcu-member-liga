"""
Unit tests for RaceScorer.

Run with:  pytest backend/tests/test_race_scorer.py -v
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from services.results.race_scorer import RaceScorer


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FINISH_POINTS = [20, 17, 15, 13, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]
SPRINT_POINTS = [5, 3, 2, 1]


def make_rider(zwift_id, finish_time=3600000, sprint_data=None):
    return {
        'zwiftId': str(zwift_id),
        'name': f'Rider {zwift_id}',
        'finishTime': finish_time,
        'finishRank': 0,
        'totalPoints': 0,
        'sprintData': sprint_data or {},
    }


def make_config(manual_dqs=None, manual_declassifications=None, manual_exclusions=None,
                sprints=None, segment_type='sprint'):
    return {
        'manualDQs': manual_dqs or [],
        'manualDeclassifications': manual_declassifications or [],
        'manualExclusions': manual_exclusions or [],
        'sprints': sprints or [],
        'segmentType': segment_type,
    }


@pytest.fixture
def scorer():
    return RaceScorer(
        finish_points_scheme=FINISH_POINTS,
        sprint_points_scheme=SPRINT_POINTS,
    )


# ---------------------------------------------------------------------------
# Finish points
# ---------------------------------------------------------------------------

class TestFinishPoints:

    def test_fastest_gets_most_points(self, scorer):
        riders = [
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=3700000),
            make_rider(3, finish_time=3800000),
        ]
        result = scorer.calculate_results(riders, make_config())
        by_id = {r['zwiftId']: r for r in result}
        assert by_id['1']['finishPoints'] == FINISH_POINTS[0]
        assert by_id['2']['finishPoints'] == FINISH_POINTS[1]
        assert by_id['3']['finishPoints'] == FINISH_POINTS[2]

    def test_dnf_rider_gets_no_finish_points(self, scorer):
        riders = [
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=0),   # DNF
        ]
        result = scorer.calculate_results(riders, make_config())
        by_id = {r['zwiftId']: r for r in result}
        assert by_id['1']['finishPoints'] > 0
        assert by_id['2']['finishPoints'] == 0

    def test_finish_rank_assigned_correctly(self, scorer):
        riders = [
            make_rider(3, finish_time=3800000),
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=3700000),
        ]
        result = scorer.calculate_results(riders, make_config())
        by_id = {r['zwiftId']: r for r in result}
        assert by_id['1']['finishRank'] == 1
        assert by_id['2']['finishRank'] == 2
        assert by_id['3']['finishRank'] == 3

    def test_empty_riders_returns_empty(self, scorer):
        result = scorer.calculate_results([], make_config())
        assert result == []


# ---------------------------------------------------------------------------
# Manual DQ / Declassification / Exclusion
# ---------------------------------------------------------------------------

class TestManualOverrides:

    def test_dq_rider_is_disqualified(self, scorer):
        riders = [make_rider(1), make_rider(2)]
        config = make_config(manual_dqs=['1'])
        result = scorer.calculate_results(riders, config)
        by_id = {r['zwiftId']: r for r in result}
        assert by_id['1']['disqualified'] is True
        assert by_id['1']['finishPoints'] == 0
        assert by_id['2']['disqualified'] is False

    def test_declassified_rider_appears_after_valid_riders(self, scorer):
        riders = [
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=3700000),  # declassified
            make_rider(3, finish_time=3800000),
        ]
        config = make_config(manual_declassifications=['2'])
        result = scorer.calculate_results(riders, config)
        by_id = {r['zwiftId']: r for r in result}
        # Declassified rider's rank should be worse than valid riders
        assert by_id['2']['declassified'] is True
        assert by_id['2']['finishRank'] > by_id['1']['finishRank']
        assert by_id['2']['finishRank'] > by_id['3']['finishRank']

    def test_excluded_rider_absent_from_results(self, scorer):
        riders = [make_rider(1), make_rider(2)]
        config = make_config(manual_exclusions=['1'])
        result = scorer.calculate_results(riders, config)
        ids = [r['zwiftId'] for r in result]
        assert '1' not in ids
        assert '2' in ids

    def test_dq_and_exclusion_together(self, scorer):
        riders = [make_rider(1), make_rider(2), make_rider(3)]
        config = make_config(manual_dqs=['2'], manual_exclusions=['3'])
        result = scorer.calculate_results(riders, config)
        by_id = {r['zwiftId']: r for r in result}
        assert '3' not in by_id
        assert by_id['2']['disqualified'] is True
        assert by_id['1']['disqualified'] is False


# ---------------------------------------------------------------------------
# Empty / edge-case scenarios
# ---------------------------------------------------------------------------

class TestEdgeCases:

    def test_all_riders_dnf(self, scorer):
        riders = [make_rider(1, finish_time=0), make_rider(2, finish_time=0)]
        result = scorer.calculate_results(riders, make_config())
        for r in result:
            assert r['finishPoints'] == 0
            assert r['finishRank'] == 0

    def test_scorer_without_points_scheme(self):
        scorer = RaceScorer(finish_points_scheme=[], sprint_points_scheme=[])
        riders = [make_rider(1), make_rider(2)]
        result = scorer.calculate_results(riders, make_config())
        for r in result:
            assert r['finishPoints'] == 0

    def test_more_riders_than_points_scheme_entries(self, scorer):
        # RaceScorer should assign 0 points beyond the end of the scheme.
        riders = [make_rider(i, finish_time=3600000 + i * 1000) for i in range(1, 25)]
        result = scorer.calculate_results(riders, make_config())
        by_id = {r['zwiftId']: r for r in result}
        # First rider gets full points; riders beyond scheme get 0.
        assert by_id['1']['finishPoints'] == FINISH_POINTS[0]
        assert by_id['20']['finishPoints'] == 0

    def test_dnf_does_not_receive_or_influence_sprint_points(self, scorer):
        riders = [
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=3700000),
            make_rider(3, finish_time=0),  # DNF with fast split that should be ignored
        ]
        sprints = [{'id': 'seg1', 'count': 1, 'key': 'seg1_1', 'name': 'Sprint 1'}]
        segment_efforts = {
            'seg1': [
                {'athleteId': '3', 'elapsed': 1000, 'worldTime': 100, 'avgPower': 400},
                {'athleteId': '1', 'elapsed': 1200, 'worldTime': 200, 'avgPower': 350},
                {'athleteId': '2', 'elapsed': 1300, 'worldTime': 300, 'avgPower': 340},
            ]
        }
        result = scorer.calculate_results(
            riders,
            make_config(sprints=sprints, segment_type='sprint'),
            segment_efforts_map=segment_efforts,
        )
        by_id = {r['zwiftId']: r for r in result}

        assert by_id['1']['sprintPoints'] == SPRINT_POINTS[0]
        assert by_id['2']['sprintPoints'] == SPRINT_POINTS[1]
        assert by_id['3']['sprintPoints'] == 0
        assert by_id['3']['sprintDetails'] == {}
        assert by_id['3']['totalPoints'] == 0

    def test_wc_status_kept_without_forced_dq_scoring(self, scorer):
        riders = [
            make_rider(1, finish_time=3600000),
            {**make_rider(2, finish_time=3700000), 'raceStatus': 'WC'},
        ]
        result = scorer.calculate_results(riders, make_config())
        by_id = {r['zwiftId']: r for r in result}

        assert by_id['2']['raceStatus'] == 'WC'
        assert by_id['2']['finishPoints'] > 0
        assert by_id['2']['totalPoints'] > 0

    def test_provisional_mode_allows_sprint_points_for_non_finishers(self, scorer):
        riders = [
            make_rider(1, finish_time=0),
            make_rider(2, finish_time=0),
        ]
        sprints = [{'id': 'seg1', 'count': 1, 'key': 'seg1_1', 'name': 'Sprint 1'}]
        segment_efforts = {
            'seg1': [
                {'athleteId': '1', 'elapsed': 1200, 'worldTime': 200, 'avgPower': 350},
                {'athleteId': '2', 'elapsed': 1300, 'worldTime': 300, 'avgPower': 340},
            ]
        }
        result = scorer.calculate_results(
            riders,
            make_config(sprints=sprints, segment_type='sprint'),
            segment_efforts_map=segment_efforts,
            allow_dnf_sprint_points=True,
        )
        by_id = {r['zwiftId']: r for r in result}

        assert by_id['1']['finishPoints'] == 0
        assert by_id['2']['finishPoints'] == 0
        assert by_id['1']['sprintPoints'] == SPRINT_POINTS[0]
        assert by_id['2']['sprintPoints'] == SPRINT_POINTS[1]

    def test_multiple_passings_of_same_segment_map_to_distinct_counts(self, scorer):
        """CvC / Innsbruck-style: same segment id crossed 3 times on lap 1."""
        riders = [
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=3700000),
        ]
        sprints = [
            {'id': '18245132094', 'count': 1, 'key': '18245132094_1', 'name': 'Leg Snapper KOM', 'lap': 1},
            {'id': '18245132094', 'count': 2, 'key': '18245132094_2', 'name': 'Leg Snapper KOM', 'lap': 1},
            {'id': '18245132094', 'count': 3, 'key': '18245132094_3', 'name': 'Leg Snapper KOM', 'lap': 1},
        ]
        # Chronological crossings: rider 1 wins pass 1 & 3; rider 2 wins pass 2.
        segment_efforts = {
            '18245132094': [
                {'athleteId': '1', 'elapsed': 1000, 'worldTime': 1000, 'avgPower': 400},
                {'athleteId': '2', 'elapsed': 1100, 'worldTime': 1100, 'avgPower': 390},
                {'athleteId': '2', 'elapsed': 1000, 'worldTime': 5000, 'avgPower': 410},
                {'athleteId': '1', 'elapsed': 1200, 'worldTime': 5200, 'avgPower': 380},
                {'athleteId': '1', 'elapsed': 1000, 'worldTime': 9000, 'avgPower': 420},
                {'athleteId': '2', 'elapsed': 1300, 'worldTime': 9300, 'avgPower': 370},
            ]
        }
        result = scorer.calculate_results(
            riders,
            make_config(sprints=sprints, segment_type='sprint'),
            segment_efforts_map=segment_efforts,
        )
        by_id = {r['zwiftId']: r for r in result}

        assert set(by_id['1']['sprintData'].keys()) == {
            '18245132094_1', '18245132094_2', '18245132094_3',
        }
        assert by_id['1']['sprintData']['18245132094_1']['worldTime'] == 1000
        assert by_id['1']['sprintData']['18245132094_2']['worldTime'] == 5200
        assert by_id['1']['sprintData']['18245132094_3']['worldTime'] == 9000

        # Ranked per occurrence by worldTime (first across); sprintDetails holds points.
        assert by_id['1']['sprintData']['18245132094_1']['rank'] == 1
        assert by_id['2']['sprintData']['18245132094_2']['rank'] == 1
        assert by_id['1']['sprintData']['18245132094_3']['rank'] == 1
        assert by_id['1']['sprintDetails']['18245132094_1'] == SPRINT_POINTS[0]
        assert by_id['2']['sprintDetails']['18245132094_2'] == SPRINT_POINTS[0]
        assert by_id['1']['sprintPoints'] == SPRINT_POINTS[0] * 2 + SPRINT_POINTS[1]
        assert by_id['2']['sprintPoints'] == SPRINT_POINTS[0] + SPRINT_POINTS[1] * 2

    def test_first_across_beats_faster_elapsed(self, scorer):
        """FAL/sprint points go to the first rider over the line, not the fastest effort."""
        riders = [
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=3700000),
        ]
        sprints = [{'id': 'seg1', 'count': 1, 'key': 'seg1_1', 'name': 'Sprint 1'}]
        segment_efforts = {
            'seg1': [
                {
                    'athleteId': '1',
                    'elapsed': 1000,
                    'worldTime': 500,
                    'avgPower': 450,
                },
                {
                    'athleteId': '2',
                    'elapsed': 2000,
                    'worldTime': 100,
                    'avgPower': 300,
                },
            ]
        }
        result = scorer.calculate_results(
            riders,
            make_config(sprints=sprints, segment_type='sprint'),
            segment_efforts_map=segment_efforts,
        )
        by_id = {r['zwiftId']: r for r in result}
        assert by_id['2']['sprintDetails']['seg1_1'] == SPRINT_POINTS[0]
        assert by_id['1']['sprintDetails']['seg1_1'] == SPRINT_POINTS[1]
        assert by_id['2']['sprintData']['seg1_1']['rank'] == 1
        assert by_id['1']['sprintData']['seg1_1']['rank'] == 2

    def test_leadin_crossing_is_not_the_first_sprint(self, scorer):
        """Duchy Estate: Zwift records the banner once on the lead-in, then once per lap."""
        riders = [
            make_rider(1, finish_time=3600000),
            make_rider(2, finish_time=0),  # only reached the lead-in banner
        ]
        sprints = [
            {'id': '5355517195', 'count': 1, 'lap': 1, 'key': '5355517195_1', 'name': 'Yorkshire Sprint'},
            {'id': '5355517195', 'count': 2, 'lap': 2, 'key': '5355517195_2', 'name': 'Yorkshire Sprint'},
        ]
        segment_efforts = {
            '5355517195': [
                {'athleteId': '1', 'elapsed': 22000, 'worldTime': 100, 'avgPower': 300},  # lead-in
                {'athleteId': '2', 'elapsed': 24000, 'worldTime': 110, 'avgPower': 200},  # lead-in only
                {'athleteId': '1', 'elapsed': 17000, 'worldTime': 400, 'avgPower': 500},  # lap 1
                {'athleteId': '1', 'elapsed': 18000, 'worldTime': 700, 'avgPower': 480},  # lap 2
            ]
        }
        config = make_config(sprints=sprints)
        config['leadinSegmentIds'] = ['5355517195']
        result = scorer.calculate_results(
            riders,
            config,
            segment_efforts_map=segment_efforts,
            allow_dnf_sprint_points=True,
        )
        by_id = {r['zwiftId']: r for r in result}

        assert by_id['1']['sprintData']['5355517195_1']['worldTime'] == 400
        assert by_id['1']['sprintData']['5355517195_2']['worldTime'] == 700
        assert by_id['2']['sprintData'] == {}
        assert by_id['2']['sprintPoints'] == 0

    def test_explicit_lap_zero_keeps_the_leadin_crossing(self, scorer):
        riders = [make_rider(1, finish_time=3600000)]
        sprints = [
            {'id': '5355517195', 'count': 1, 'lap': 0, 'key': '5355517195_1', 'name': 'Yorkshire Sprint'},
        ]
        segment_efforts = {
            '5355517195': [
                {'athleteId': '1', 'elapsed': 22000, 'worldTime': 100, 'avgPower': 300},
                {'athleteId': '1', 'elapsed': 17000, 'worldTime': 400, 'avgPower': 500},
            ]
        }
        config = make_config(sprints=sprints)
        config['leadinSegmentIds'] = ['5355517195']
        result = scorer.calculate_results(riders, config, segment_efforts_map=segment_efforts)
        by_id = {r['zwiftId']: r for r in result}
        assert by_id['1']['sprintData']['5355517195_1']['worldTime'] == 100

    def test_optional_leadin_row_scores_the_peeled_crossing(self, scorer):
        """Count 0 is the lead-in checkbox. Counts 1 and 2 stay the race laps."""
        riders = [make_rider(1, finish_time=3600000)]
        sprints = [
            {'id': '5355517195', 'count': 0, 'lap': 0, 'key': '5355517195_0', 'name': 'Yorkshire Sprint'},
            {'id': '5355517195', 'count': 1, 'lap': 1, 'key': '5355517195_1', 'name': 'Yorkshire Sprint'},
            {'id': '5355517195', 'count': 2, 'lap': 2, 'key': '5355517195_2', 'name': 'Yorkshire Sprint'},
        ]
        segment_efforts = {
            '5355517195': [
                {'athleteId': '1', 'elapsed': 22000, 'worldTime': 100, 'avgPower': 300},
                {'athleteId': '1', 'elapsed': 17000, 'worldTime': 400, 'avgPower': 500},
                {'athleteId': '1', 'elapsed': 18000, 'worldTime': 700, 'avgPower': 480},
            ]
        }
        config = make_config(sprints=sprints)
        config['leadinSegmentIds'] = ['5355517195']
        result = scorer.calculate_results(riders, config, segment_efforts_map=segment_efforts)
        data = result[0]['sprintData']
        assert data['5355517195_0']['worldTime'] == 100
        assert data['5355517195_1']['worldTime'] == 400
        assert data['5355517195_2']['worldTime'] == 700
