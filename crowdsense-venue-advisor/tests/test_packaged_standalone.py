"""Isolated temporary-file compatibility tests matching Agensi's execution model.

Copies ONLY `scripts/analyze_venue.py` and `scripts/route_and_advise.py` into
separate empty temp directories (no sibling modules, no reference files) and
executes all 10 required compatibility checks.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
STAGE1_SRC = SKILL_ROOT / "scripts" / "analyze_venue.py"
STAGE2_SRC = SKILL_ROOT / "scripts" / "route_and_advise.py"
SCHEMA_PATH = SKILL_ROOT / "references" / "output-schema.json"


def _logic_size(script_path: Path, marker: str) -> int:
    text = script_path.read_text(encoding="utf-8")
    start = text.index(marker) + len(marker)
    end = text.index("'''", start)
    data_bytes = len(text[start:end].encode("utf-8"))
    return len(text.encode("utf-8")) - data_bytes


class TestPackagedStandalone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        cls.tmp1_obj = tempfile.TemporaryDirectory()
        cls.tmp2_obj = tempfile.TemporaryDirectory()
        cls.tmp1 = Path(cls.tmp1_obj.name)
        cls.tmp2 = Path(cls.tmp2_obj.name)
        cls.stage1 = cls.tmp1 / "analyze_venue.py"
        cls.stage2 = cls.tmp2 / "route_and_advise.py"
        shutil.copy2(STAGE1_SRC, cls.stage1)
        shutil.copy2(STAGE2_SRC, cls.stage2)

    @classmethod
    def tearDownClass(cls):
        cls.tmp1_obj.cleanup()
        cls.tmp2_obj.cleanup()

    def _run_pipeline(self, raw_input: str) -> tuple[int, dict]:
        p1 = subprocess.run(
            [sys.executable, str(self.stage1), "--no-timestamp"],
            input=raw_input,
            text=True,
            capture_output=True,
            cwd=str(self.tmp1),
            check=False,
        )
        self.assertEqual(p1.stderr, "", f"Stage 1 stderr: {p1.stderr}")
        p2 = subprocess.run(
            [sys.executable, str(self.stage2)],
            input=p1.stdout,
            text=True,
            capture_output=True,
            cwd=str(self.tmp2),
            check=False,
        )
        self.assertEqual(p2.stderr, "", f"Stage 2 stderr: {p2.stderr}")
        return p2.returncode, json.loads(p2.stdout)

    def test_01_normal_supplied_data_request(self):
        payload = {
            "query": "Route from Section A to Main Gate",
            "mode": "supplied_data",
            "origin": "Section A",
            "destination": "Main Gate",
            "zone_counts": {"Concourse North": 1800, "Concourse South": 500},
        }
        code, out = self._run_pipeline(json.dumps(payload))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "ok")
        self.assertFalse(out["is_simulated"])
        self.assertEqual(out["response"]["route"]["routing_mode"], "crowd_weighted_rerouted")
        self.assertEqual(out["response"]["route"]["avoided_zones"], ["Concourse North"])

    def test_02_explicit_simulation_mode(self):
        payload = {
            "query": "Simulate halftime crowd",
            "mode": "simulation",
            "event_phase": "halftime",
            "service_type": "food",
        }
        code, out = self._run_pipeline(json.dumps(payload))
        self.assertEqual(code, 0)
        self.assertTrue(out["is_simulated"])
        self.assertEqual(out["meta"]["provenance"]["zone_counts"], "simulated_scenario_profile")
        self.assertEqual(len(out["response"]["crowd_level"]["missing_zones"]), 0)

    def test_03_partial_occupancy_data(self):
        code, out = self._run_pipeline(json.dumps({"query": "Check Section A", "zone_counts": {"Section A": 2500}}))
        self.assertEqual(code, 0)
        cl = out["response"]["crowd_level"]
        self.assertEqual(cl["status"], "partial")
        self.assertEqual(cl["density_percentage"], 50.0)
        self.assertEqual(len(cl["missing_zones"]), 9)
        self.assertFalse(cl["is_simulated"])

    def test_04_over_capacity_occupancy(self):
        code, out = self._run_pipeline(json.dumps({"query": "Over capacity", "zone_counts": {"Section A": 5500}}))
        self.assertEqual(code, 0)
        entry = out["response"]["crowd_level"]["zone_report"]["Section A"]
        self.assertEqual(entry["percentage"], 110.0)
        self.assertTrue(entry["over_capacity"])
        cw = out["response"]["crowd_level"]["congestion_warnings"][0]
        self.assertIn("not a safety assessment", cw["message"].lower())

    def test_05_queue_estimation_with_phase_modifier(self):
        payload = {
            "query": "Halftime food queue",
            "event_phase": "halftime",
            "service_type": "food",
            "queue_lengths": {"Food Court Alpha": 10},
        }
        code, out = self._run_pipeline(json.dumps(payload))
        self.assertEqual(code, 0)
        wt = out["response"]["wait_time"]
        self.assertEqual(wt["base_estimated_minutes"], 15.0)
        self.assertEqual(wt["phase_modifier_minutes"], 3)
        self.assertEqual(wt["estimated_minutes"], 18)
        self.assertEqual(wt["range_minutes"], [15, 21])

    def test_06_custom_venue_graph_input(self):
        payload = {
            "query": "Lobby to Hall",
            "origin": "Lobby",
            "destination": "Hall",
            "custom_venue_graph": {
                "topology_type": "user_supplied",
                "is_real_venue": True,
                "nodes": [{"id": "Lobby", "zone": "Entry Plaza"}, {"id": "Hall", "zone": "Concourse South"}],
                "edges": [{"from": "Lobby", "to": "Hall", "distance_m": 60, "corridor_zone": "Concourse South", "include_endpoint_zones": False}],
            },
        }
        code, out = self._run_pipeline(json.dumps(payload))
        self.assertEqual(code, 0)
        self.assertEqual(out["response"]["route"]["topology_type"], "user_supplied")
        self.assertTrue(out["response"]["route"]["is_real_venue"])
        self.assertEqual(out["response"]["route"]["routing_mode"], "baseline_distance_only")

    def test_07_invalid_json_and_invalid_input(self):
        c1, o1 = self._run_pipeline("{broken json")
        self.assertEqual(c1, 2)
        self.assertEqual(o1["status"], "invalid_input")
        self.assertEqual(o1["errors"][0]["code"], "INVALID_JSON")

        c2, o2 = self._run_pipeline(json.dumps({"query": "Go", "origin": "NoSuchGate"}))
        self.assertEqual(c2, 2)
        self.assertEqual(o2["status"], "invalid_input")
        self.assertEqual(o2["errors"][0]["code"], "UNKNOWN_NODE")

    def test_08_sibling_files_unavailable_in_separate_temp_dirs(self):
        self.assertEqual([p.name for p in self.tmp1.iterdir()], ["analyze_venue.py"])
        self.assertEqual([p.name for p in self.tmp2.iterdir()], ["route_and_advise.py"])
        code, out = self._run_pipeline(json.dumps({"query": "Any data?"}))
        self.assertEqual(code, 0)
        self.assertEqual(out["response"]["crowd_level"]["status"], "unavailable")

    def test_09_json_output_matches_schema_contract(self):
        code, out = self._run_pipeline(json.dumps({"query": "Status", "mode": "simulation", "event_phase": "during"}))
        self.assertEqual(code, 0)
        ok_def = self.schema["$defs"]["ok_response"]
        self.assertEqual(set(out.keys()), set(ok_def["properties"].keys()))
        self.assertFalse(out["meta"]["live_sensor_data"])
        for forbidden in ("model", "agents_response_time_ms", "confidence"):
            self.assertNotIn(forbidden, out["meta"])

    def test_10_both_scripts_under_20kb_logic_agensi_guideline(self):
        s1_logic = _logic_size(STAGE1_SRC, "EMBEDDED_DATA_JSON = r'''")
        s2_logic = _logic_size(STAGE2_SRC, "EMBEDDED_TOPOLOGY_JSON = r'''")
        self.assertLess(s1_logic, 20 * 1024, f"analyze_venue.py logic={s1_logic} B >= 20 KB")
        self.assertLess(s2_logic, 20 * 1024, f"route_and_advise.py logic={s2_logic} B >= 20 KB")


if __name__ == "__main__":
    unittest.main()
