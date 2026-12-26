import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SCRIPTS_DIR))

from route_optimizer import edge_cost, optimize_route
from schemas import load_venue_model


class TestRouteOptimizer(unittest.TestCase):
    def setUp(self):
        self.venue = load_venue_model()

    def test_missing_occupancy_uses_baseline_distance_only(self):
        route, warnings = optimize_route(
            origin="Section A",
            destination="Main Gate",
            venue_model=self.venue,
            zone_report={},
            mode="supplied_data",
        )
        self.assertEqual(route["status"], "computed")
        self.assertEqual(route["routing_mode"], "baseline_distance_only")
        self.assertEqual(route["data_origin"], "distance_only_no_crowd_data")
        self.assertFalse(route["congestion_avoided"])
        self.assertEqual(route["topology_type"], "synthetic_example")
        self.assertFalse(route["is_real_venue"])
        self.assertEqual(route["summary"], "Section A → Concourse North → Main Gate")
        self.assertEqual(route["distance_m"], 95.0)
        self.assertTrue(any("no crowd/congestion data" in w.lower() for w in warnings))

    def test_unrelated_endpoint_occupancy_does_not_penalize_corridor(self):
        # Edge Section A -> Concourse North has corridor_zone='Concourse North'
        # and include_endpoint_zones=false. Full seating in Section A must NOT
        # penalize the corridor edge.
        edge = {
            "from": "Section A",
            "to": "Concourse North",
            "distance_m": 35,
            "corridor_zone": "Concourse North",
            "include_endpoint_zones": False,
        }
        node_zone_map = {"Section A": "Section A", "Concourse North": "Concourse North"}
        zone_report = {
            "Section A": {"level": "high", "percentage": 95.0, "data_origin": "user_supplied"},
            "Concourse North": {"level": "low", "percentage": 20.0, "data_origin": "user_supplied"},
        }
        cost, obs, unobs, high_z = edge_cost(edge, node_zone_map, zone_report, use_crowd_penalties=True)
        self.assertEqual(cost, 35.0)
        self.assertEqual(obs, ["Concourse North"])
        self.assertEqual(high_z, [])

        # Confirm the opposite: when include_endpoint_zones=True, endpoint IS penalized
        edge_with_ep = dict(edge, include_endpoint_zones=True)
        cost_ep, obs_ep, _, high_ep = edge_cost(edge_with_ep, node_zone_map, zone_report, use_crowd_penalties=True)
        self.assertAlmostEqual(cost_ep, 35.0 * 3.5)
        self.assertIn("Section A", obs_ep)
        self.assertIn("Section A", high_ep)

    def test_reroutes_around_congested_corridor(self):
        # Baseline Section A -> Concourse North (35) -> Main Gate (60) = 95m
        # Via South: Section A -> Concourse South (55) -> Main Gate (75) = 130m
        # With Concourse North at 90% (>85%, mult 3.5): North cost = 95 * 3.5 = 332.5 > 130.0
        zone_report = {
            "Concourse North": {"level": "high", "percentage": 90.0, "data_origin": "user_supplied"},
            "Concourse South": {"level": "low", "percentage": 25.0, "data_origin": "user_supplied"},
        }
        route, warnings = optimize_route(
            origin="Section A",
            destination="Main Gate",
            venue_model=self.venue,
            zone_report=zone_report,
            mode="supplied_data",
        )
        self.assertEqual(route["routing_mode"], "crowd_weighted_rerouted")
        self.assertTrue(route["congestion_avoided"])
        self.assertEqual(route["avoided_zones"], ["Concourse North"])
        self.assertEqual(route["summary"], "Section A → Concourse South → Main Gate")
        self.assertEqual(route["distance_m"], 130.0)
        self.assertEqual(route["data_origin"], "partial_user_supplied")

    def test_partial_occupancy_marks_unobserved_zones_on_route(self):
        # Only Concourse North observed (low); Concourse South missing
        zone_report = {
            "Concourse North": {"level": "low", "percentage": 20.0, "data_origin": "user_supplied"}
        }
        route, _ = optimize_route(
            origin="Section A",
            destination="Main Gate",
            venue_model=self.venue,
            zone_report=zone_report,
            mode="supplied_data",
        )
        self.assertEqual(route["routing_mode"], "crowd_weighted_same_as_baseline")
        self.assertFalse(route["congestion_avoided"])

        # Now only Section C observed; route via Concourse South leaves Concourse South unobserved
        zone_report2 = {
            "Section C": {"level": "low", "percentage": 20.0, "data_origin": "user_supplied"}
        }
        route2, warnings2 = optimize_route(
            origin="Section C",
            destination="South Gate",
            venue_model=self.venue,
            zone_report=zone_report2,
            mode="supplied_data",
        )
        self.assertIn("Concourse South", route2["unobserved_zones_on_route"])
        self.assertTrue(any("without occupancy data" in w for w in warnings2))

    def test_all_routes_congested_sets_all_congested_mode(self):
        zone_report = {
            "Concourse North": {"level": "high", "percentage": 88.0, "data_origin": "user_supplied"},
            "Concourse South": {"level": "high", "percentage": 86.0, "data_origin": "user_supplied"},
        }
        route, warnings = optimize_route(
            origin="Section A",
            destination="Main Gate",
            venue_model=self.venue,
            zone_report=zone_report,
            mode="supplied_data",
        )
        self.assertEqual(route["routing_mode"], "crowd_weighted_all_congested")
        self.assertFalse(route["congestion_avoided"])
        self.assertTrue(any("all valid routes" in w.lower() for w in warnings))

    def test_origin_equals_destination(self):
        route, _ = optimize_route(
            origin="Main Gate",
            destination="Main Gate",
            venue_model=self.venue,
            zone_report={},
            mode="supplied_data",
        )
        self.assertEqual(route["status"], "computed")
        self.assertEqual(route["distance_m"], 0.0)
        self.assertEqual(route["estimated_walk_minutes"], 0)


if __name__ == "__main__":
    unittest.main()
