"""Lead-in banner detection from Sauce route segments."""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.results.leadin_segments import finishes_on_leadin, leadin_segment_ids


DUCHY_ESTATE = "1233527301"
YORKSHIRE_SPRINT = "5355517195"


def test_duchy_estate_yorkshire_sprint_finishes_on_the_leadin():
    assert YORKSHIRE_SPRINT in leadin_segment_ids(DUCHY_ESTATE)


def test_missing_route_has_no_leadin_segments():
    assert leadin_segment_ids(None) == set()
    assert leadin_segment_ids("0") == set()


def test_a_pass_that_ends_on_the_lap_is_not_a_leadin_finish():
    assert finishes_on_leadin(-257.89, 249.76)
    assert not finishes_on_leadin(2742.32, 257.89)
    assert not finishes_on_leadin(-400.0, 900.0)
