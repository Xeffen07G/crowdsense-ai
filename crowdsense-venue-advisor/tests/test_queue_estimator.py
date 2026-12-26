import math
import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SCRIPTS_DIR))

from queue_estimator import estimate_queues
from schemas import load_venue_model, validate_request


class TestQueueEstimator(unittest.TestCase):
    def setUp(self):
        self.venue = load_venue_model()
        self.service_points = self.venue["service_points"]

    def test_halftime_food_throughput_modifier_consistency(self):
        # Food Court Alpha has throughput 40/hr. 10 people ahead -> base = 15.0 min.
        # ±15% on base 15.0 -> floor(12.75)=12, ceil(17.25)=18.
        # Halftime + food modifier = +3 min -> final = 18, range = [15, 21].
        result, warnings, prov = estimate_queues(
            service_points=self.service_points,
            zone_report={},
            service_type="food",
            queue_lengths={"Food Court Alpha": 10},
            throughput_overrides={},
            event_phase="halftime",
        )
        self.assertEqual(result["status"], "computed")
        self.assertEqual(result["service_point"], "Food Court Alpha")
        self.assertEqual(result["estimation_method"], "throughput_formula")
        self.assertEqual(result["queue_length_ahead"], 10)
        self.assertEqual(result["base_estimated_minutes"], 15.0)
        self.assertEqual(result["phase_modifier_minutes"], 3)
        self.assertEqual(result["estimated_minutes"], 18)
        expected_low = max(0, math.floor(15.0 * 0.85)) + 3
        expected_high = math.ceil(15.0 * 1.15) + 3
        self.assertEqual(result["range_minutes"], [expected_low, expected_high])
        self.assertEqual(result["data_origin"], "user_supplied")
        self.assertEqual(prov, "partial_user_supplied")

    def test_post_event_gate_modifier_does_not_affect_food(self):
        food_res, _, _ = estimate_queues(
            service_points=self.service_points,
            zone_report={},
            service_type="food",
            queue_lengths={"Food Court Alpha": 20},
            throughput_overrides={},
            event_phase="post-event",
        )
        self.assertEqual(food_res["phase_modifier_minutes"], 0)
        self.assertEqual(food_res["estimated_minutes"], 30)

        gate_res, _, _ = estimate_queues(
            service_points=self.service_points,
            zone_report={},
            service_type="gate",
            queue_lengths={"Main Gate": 20},
            throughput_overrides={},
            event_phase="post-event",
        )
        self.assertEqual(gate_res["phase_modifier_minutes"], 5)
        self.assertEqual(gate_res["base_estimated_minutes"], 10.0)
        self.assertEqual(gate_res["estimated_minutes"], 15)

    def test_missing_throughput_for_restroom_does_not_fabricate_formula(self):
        # Restroom Block 1-4 have throughput_per_hour = null.
        res_no_occ, warnings, _ = estimate_queues(
            service_points=self.service_points,
            zone_report={},
            service_type="restroom",
            queue_lengths={"Restroom Block 1": 12},
            throughput_overrides={},
            event_phase="halftime",
        )
        self.assertEqual(res_no_occ["status"], "unavailable")
        self.assertEqual(res_no_occ["estimation_method"], "unavailable")
        self.assertIsNone(res_no_occ["estimated_minutes"])
        self.assertTrue(any("throughput is unavailable" in w for w in warnings))

        # When zone occupancy IS available, falls back explicitly to rough density tier
        res_with_occ, _, _ = estimate_queues(
            service_points=self.service_points,
            zone_report={
                "Concourse North": {
                    "level": "medium",
                    "percentage": 55.0,
                    "data_origin": "user_supplied",
                }
            },
            service_type="restroom",
            queue_lengths={"Restroom Block 1": 12},
            throughput_overrides={},
            event_phase="halftime",
        )
        self.assertEqual(res_with_occ["estimation_method"], "density_tier_rough_estimate")
        self.assertEqual(res_with_occ["data_origin"], "derived_from_user_occupancy")
        self.assertEqual(res_with_occ["phase_modifier_minutes"], 0)
        self.assertEqual(res_with_occ["range_minutes"], [5, 8])

    def test_zero_throughput_override_rejected_as_invalid_input(self):
        _, errors, _ = validate_request(
            {
                "query": "Wait at food court",
                "service_type": "food",
                "queue_lengths": {"Food Court Alpha": 5},
                "throughput_overrides": {"Food Court Alpha": 0},
            },
            self.venue,
        )
        self.assertTrue(any(e["code"] == "INVALID_THROUGHPUT" for e in errors))

    def test_ranking_prefers_faster_food_court(self):
        # Alpha: 20 / 40 * 60 = 30 min; Beta: 5 / 25 * 60 = 12 min
        res, _, prov = estimate_queues(
            service_points=self.service_points,
            zone_report={},
            service_type="food",
            queue_lengths={"Food Court Alpha": 20, "Food Court Beta": 5},
            throughput_overrides={},
            event_phase="during",
        )
        self.assertEqual(prov, "user_supplied")
        self.assertEqual(res["service_point"], "Food Court Beta")
        self.assertEqual(res["ranked_alternatives"][0]["service_point"], "Food Court Beta")
        self.assertEqual(res["ranked_alternatives"][1]["service_point"], "Food Court Alpha")


if __name__ == "__main__":
    unittest.main()
