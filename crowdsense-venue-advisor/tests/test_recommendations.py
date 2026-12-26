import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SCRIPTS_DIR))

from recommendations import generate_recommendation


class TestRecommendations(unittest.TestCase):
    def test_congestion_warning_returns_advisory_without_unsafe_claim(self):
        crowd = {
            "status": "partial",
            "overall": "high",
            "density_percentage": 110.0,
            "is_simulated": False,
            "congestion_warnings": [
                {
                    "zone": "Section A",
                    "percentage": 110.0,
                    "type": "over_capacity",
                    "message": "Section A is at 110.0% of listed capacity (>100%). Threshold-based congestion indicator only — not a safety assessment.",
                }
            ],
        }
        route = {"congestion_avoided": True, "summary": "Section A → Concourse South → Main Gate", "avoided_zones": ["Concourse North"]}
        wait = {"status": "skipped", "ranked_alternatives": []}
        rec = generate_recommendation(crowd, route, wait, event_phase="halftime", mode="supplied_data")
        self.assertEqual(rec["category"], "congestion_advisory")
        self.assertEqual(rec["urgency"], "high")
        self.assertNotIn("unsafe", rec["primary"].lower())
        self.assertTrue(rec["primary"])
        self.assertTrue(rec["secondary"])

    def test_missing_data_returns_data_needed(self):
        crowd = {"status": "unavailable", "overall": "unknown", "density_percentage": None, "is_simulated": False, "congestion_warnings": []}
        route = {"status": "skipped", "routing_mode": "skipped"}
        wait = {"status": "skipped", "ranked_alternatives": []}
        rec = generate_recommendation(crowd, route, wait, event_phase=None, mode="supplied_data")
        self.assertEqual(rec["category"], "data_needed")
        self.assertEqual(rec["urgency"], "low")
        self.assertIn("simulation", rec["secondary"].lower())

    def test_simulation_mode_adds_disclaimer_note(self):
        crowd = {"status": "computed", "overall": "low", "density_percentage": 30.0, "is_simulated": True, "congestion_warnings": []}
        route = {"status": "skipped", "routing_mode": "skipped"}
        wait = {"status": "skipped", "ranked_alternatives": []}
        rec = generate_recommendation(crowd, route, wait, event_phase="pre-event", mode="simulation")
        self.assertTrue(any("simulation mode" in n.lower() for n in rec["notes"]))


if __name__ == "__main__":
    unittest.main()
