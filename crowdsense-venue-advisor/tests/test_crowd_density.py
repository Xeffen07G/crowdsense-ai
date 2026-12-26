import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SCRIPTS_DIR))

from crowd_density import analyze_crowd_density, classify_tier
from schemas import load_venue_model


class TestCrowdDensity(unittest.TestCase):
    def setUp(self):
        self.venue = load_venue_model()
        self.zones = self.venue["zones"]
        self.profiles = self.venue["scenario_profiles"]

    def test_tier_boundaries(self):
        self.assertEqual(classify_tier(0.0), "low")
        self.assertEqual(classify_tier(39.9), "low")
        self.assertEqual(classify_tier(40.0), "medium")
        self.assertEqual(classify_tier(70.0), "medium")
        self.assertEqual(classify_tier(70.1), "high")
        self.assertEqual(classify_tier(110.0), "high")

    def test_occupancy_exceeding_100_percent_not_clamped(self):
        result, warnings, prov = analyze_crowd_density(
            zones=self.zones,
            zone_counts={"Section A": 5500},
            previous_zone_counts={},
            mode="supplied_data",
            event_phase="during",
            scenario_profiles=self.profiles,
        )
        entry = result["zone_report"]["Section A"]
        self.assertEqual(entry["percentage"], 110.0)
        self.assertTrue(entry["over_capacity"])
        self.assertEqual(entry["level"], "high")
        self.assertEqual(prov, "partial_user_supplied")
        self.assertEqual(len(result["congestion_warnings"]), 1)
        cw = result["congestion_warnings"][0]
        self.assertEqual(cw["type"], "over_capacity")
        self.assertIn("not a safety assessment", cw["message"].lower())

    def test_partial_occupancy_does_not_silently_fill(self):
        result, warnings, prov = analyze_crowd_density(
            zones=self.zones,
            zone_counts={"Section A": 2500, "Concourse North": 1000},
            previous_zone_counts={},
            mode="supplied_data",
            event_phase="halftime",
            scenario_profiles=self.profiles,
        )
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["is_simulated"])
        self.assertEqual(prov, "partial_user_supplied")
        self.assertEqual(len(result["zone_report"]), 2)
        self.assertEqual(len(result["missing_zones"]), len(self.zones) - 2)
        self.assertIn("Concourse South", result["missing_zones"])
        # Capacity-weighted over observed zones only: (2500 + 1000) / (5000 + 2000) = 50.0%
        self.assertEqual(result["density_percentage"], 50.0)
        self.assertEqual(result["coverage_ratio"], 0.2)
        self.assertTrue(any("Partial occupancy coverage" in w for w in warnings))

    def test_normal_mode_vs_explicit_simulation_mode(self):
        # Normal mode with no zone_counts -> unavailable
        normal_res, _, normal_prov = analyze_crowd_density(
            zones=self.zones,
            zone_counts={},
            previous_zone_counts={},
            mode="supplied_data",
            event_phase="halftime",
            scenario_profiles=self.profiles,
        )
        self.assertEqual(normal_res["status"], "unavailable")
        self.assertEqual(normal_res["overall"], "unknown")
        self.assertIsNone(normal_res["density_percentage"])
        self.assertEqual(normal_prov, "missing")
        self.assertFalse(normal_res["is_simulated"])

        # Explicit simulation mode -> fills from scenario_profiles & tags simulated
        sim_res, sim_warnings, sim_prov = analyze_crowd_density(
            zones=self.zones,
            zone_counts={},
            previous_zone_counts={},
            mode="simulation",
            event_phase="halftime",
            scenario_profiles=self.profiles,
        )
        self.assertEqual(sim_res["status"], "computed")
        self.assertTrue(sim_res["is_simulated"])
        self.assertEqual(sim_prov, "simulated_scenario_profile")
        self.assertEqual(len(sim_res["missing_zones"]), 0)
        for zentry in sim_res["zone_report"].values():
            self.assertEqual(zentry["data_origin"], "simulated_scenario_profile")
            self.assertEqual(zentry["trend"], "unknown")
        self.assertTrue(any("simulation mode" in w.lower() for w in sim_warnings))

    def test_high_density_alert_boundary_and_disclaimer(self):
        # Exactly 85.0% should NOT trigger >85% warning
        at_85, _, _ = analyze_crowd_density(
            zones=self.zones,
            zone_counts={"Concourse North": 1700},
            previous_zone_counts={},
            mode="supplied_data",
            event_phase=None,
        )
        self.assertEqual(at_85["zone_report"]["Concourse North"]["percentage"], 85.0)
        self.assertEqual(len(at_85["congestion_warnings"]), 0)

        # 85.1% SHOULD trigger >85% warning with non-safety disclaimer
        above_85, _, _ = analyze_crowd_density(
            zones=self.zones,
            zone_counts={"Concourse North": 1702},
            previous_zone_counts={},
            mode="supplied_data",
            event_phase=None,
        )
        self.assertEqual(len(above_85["congestion_warnings"]), 1)
        msg = above_85["congestion_warnings"][0]["message"].lower()
        self.assertIn("not a safety assessment", msg)

    def test_trend_calculation_and_unknown_default(self):
        res, _, _ = analyze_crowd_density(
            zones=self.zones,
            zone_counts={"Concourse North": 1600, "Concourse South": 800},
            previous_zone_counts={"Concourse North": 1400},
            mode="supplied_data",
            event_phase=None,
        )
        self.assertEqual(res["zone_report"]["Concourse North"]["trend"], "increasing")
        self.assertEqual(res["zone_report"]["Concourse South"]["trend"], "unknown")


if __name__ == "__main__":
    unittest.main()
