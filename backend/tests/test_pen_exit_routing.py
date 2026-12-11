"""Tests for pen-exit lead-in segment synthesis."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.pen_exit_routing import synthesize_leadin_entries
from services.zwift_game import ZwiftGameService
from tests.dictionary_fixture import patch_game_dictionary


BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROUTES_FILE = os.path.join(BASE_DIR, "data/routes.json")
MAYAN_MASH_ROUTE_ID = "4280627426"
ACROPOLIS_SPRINT_REVERSE_ID = "-9223372035806856321"


def _load_route(name: str) -> dict:
    import json

    with open(ROUTES_FILE, encoding="utf-8") as handle:
        routes = json.load(handle)
    return next(route for route in routes if route.get("name") == name)


class PenExitRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._dictionary = patch_game_dictionary()
        cls._dictionary.start()

    @classmethod
    def tearDownClass(cls):
        cls._dictionary.stop()

    def test_mayan_mash_synthesizes_leadin_manifest(self):
        route = _load_route("Mayan Mash")
        leadin = synthesize_leadin_entries(route, BASE_DIR)

        self.assertTrue(leadin, "Expected synthesized lead-in manifest entries")
        self.assertTrue(all(entry.get("leadin") for entry in leadin))

        road_149_reverse = [
            entry
            for entry in leadin
            if entry.get("roadId") == 149 and entry.get("reverse")
        ]
        self.assertTrue(road_149_reverse, "Expected a lead-in entry on road 149 reverse")

        entry = road_149_reverse[0]
        low = min(entry["start"], entry["end"])
        high = max(entry["start"], entry["end"])
        self.assertLessEqual(low, 0.2657975578)
        self.assertGreaterEqual(high, 0.287927392)

    def test_mayan_mash_includes_acropolis_sprint_on_lead_in(self):
        game = ZwiftGameService()
        segments = game.get_event_segments(MAYAN_MASH_ROUTE_ID, laps=1)

        acropolis = [
            segment
            for segment in segments
            if segment.get("id") == ACROPOLIS_SPRINT_REVERSE_ID
        ]
        self.assertEqual(len(acropolis), 2, segments)

        lead_in = next(segment for segment in acropolis if segment.get("lap") == 0)
        lap_one = next(segment for segment in acropolis if segment.get("lap") == 1)

        self.assertEqual(lead_in["count"], 1)
        self.assertEqual(lap_one["count"], 2)
        self.assertEqual(lead_in["direction"], "reverse")
        self.assertEqual(lap_one["direction"], "reverse")

    def test_queens_highway_labels_finish_on_race_lap(self):
        """Loop sprint armed in lead-in must still appear under the race lap it finishes on.

        The pass that ends before the banner is a separate optional row (lap 0,
        count 0). It does not take the race lap's count.
        """
        game = ZwiftGameService()
        route = _load_route("Queen's Highway")
        rid = route["id"]

        one = game.get_event_segments(rid, laps=1)
        race_laps = [s for s in one if int(s.get("lap") or 0) >= 1]
        self.assertTrue(race_laps, one)
        self.assertTrue(all(s.get("lap") == 1 for s in race_laps), race_laps)

        leadin = [s for s in one if s.get("lap") == 0 and s.get("count") == 0]
        self.assertTrue(leadin, one)
        for row in leadin:
            race = next(
                s for s in race_laps if str(s.get("id")) == str(row.get("id"))
            )
            self.assertEqual(race.get("count"), 1)
            self.assertFalse(row.get("isFinish"))

        two = game.get_event_segments(rid, laps=2)
        laps_seen = sorted({s.get("lap") for s in two})
        self.assertEqual(laps_seen, [0, 1, 2], two)
        race_two = [s for s in two if int(s.get("lap") or 0) >= 1]
        self.assertEqual(sorted({s.get("lap") for s in race_two}), [1, 2])

    def test_duchy_estate_leadin_does_not_shift_race_lap_counts(self):
        game = ZwiftGameService()
        segments = game.get_event_segments("1233527301", laps=8)
        yorkshire = [s for s in segments if str(s.get("id")) == "5355517195"]
        by_lap = {s.get("lap"): s for s in yorkshire}

        self.assertEqual(sorted(by_lap), list(range(0, 9)), yorkshire)
        self.assertEqual(by_lap[0]["count"], 0)
        self.assertFalse(by_lap[0].get("isFinish"))
        for lap in range(1, 9):
            self.assertEqual(by_lap[lap]["count"], lap)
        self.assertTrue(by_lap[8].get("isFinish"))


if __name__ == "__main__":
    unittest.main()
