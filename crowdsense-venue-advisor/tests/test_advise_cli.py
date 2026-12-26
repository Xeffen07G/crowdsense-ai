import json
import subprocess
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "src"
SCHEMA_PATH = SKILL_ROOT / "references" / "output-schema.json"
ADVISE_PY = SCRIPTS_DIR / "advise.py"

sys.path.insert(0, str(SCRIPTS_DIR))
from advise import run_advisor


def _validate_keys_and_types(data: dict, schema_def: dict):
    """Lightweight stdlib assertion matching output-schema.json required keys & consts."""
    for req in schema_def.get("required", []):
        if req not in data:
            raise AssertionError(f"Missing required key '{req}'")
    if schema_def.get("additionalProperties") is False:
        allowed = set(schema_def.get("properties", {}).keys())
        extra = set(data.keys()) - allowed
        if extra:
            raise AssertionError(f"Unexpected extra keys: {sorted(extra)}")


class TestAdviseCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_unknown_origin_node_returns_complete_invalid_input(self):
        result, code = run_advisor(
            {"query": "Route me to Main Gate", "origin": "Gate Z", "destination": "Main Gate"},
            include_timestamp=False,
        )
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "invalid_input")
        _validate_keys_and_types(result, self.schema["$defs"]["invalid_input_response"])
        self.assertEqual(result["errors"][0]["code"], "UNKNOWN_NODE")
        self.assertEqual(result["errors"][0]["field"], "origin")
        self.assertIsInstance(result["errors"][0]["suggestions"], list)
        self.assertIn("modes", result["valid_options"])
        self.assertFalse(result["meta"]["live_sensor_data"])

    def test_simulation_mode_requires_event_phase(self):
        result, code = run_advisor(
            {"query": "Simulate crowd", "mode": "simulation"},
            include_timestamp=False,
        )
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "invalid_input")
        self.assertTrue(any(e["field"] == "event_phase" for e in result["errors"]))

    def test_full_ok_response_matches_schema_and_removes_fake_metadata(self):
        payload = {
            "query": "Fastest food option during halftime from Section A?",
            "mode": "simulation",
            "event_phase": "halftime",
            "origin": "Section A",
            "destination": "Food Court Beta",
            "service_type": "food",
            "queue_lengths": {"Food Court Beta": 8, "Food Court Alpha": 14},
        }
        result, code = run_advisor(payload, include_timestamp=False)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "ok")
        _validate_keys_and_types(result, self.schema["$defs"]["ok_response"])
        _validate_keys_and_types(result["response"], self.schema["$defs"]["ok_response"]["properties"]["response"])
        _validate_keys_and_types(result["meta"], self.schema["$defs"]["ok_response"]["properties"]["meta"])
        self.assertTrue(result["is_simulated"])
        self.assertFalse(result["meta"]["live_sensor_data"])
        self.assertTrue(result["meta"]["is_estimate"])
        self.assertEqual(result["meta"]["execution_path"], "python_script")
        # Ensure fabricated metadata from old sample_output.json is absent
        for forbidden in ("model", "agents_response_time_ms", "confidence"):
            self.assertNotIn(forbidden, result["meta"])

    def test_cli_stdin_invalid_json_returns_exit_code_2(self):
        proc = subprocess.run(
            [sys.executable, str(ADVISE_PY), "--no-timestamp"],
            input="{not valid json",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        out = json.loads(proc.stdout)
        self.assertEqual(out["status"], "invalid_input")
        self.assertEqual(out["errors"][0]["code"], "INVALID_JSON")

    def test_cli_custom_venue_graph_override(self):
        payload = {
            "query": "Walk from Lobby to Hall",
            "origin": "Lobby",
            "destination": "Hall",
            "zone_counts": {"Concourse South": 100},
            "custom_venue_graph": {
                "topology_type": "user_supplied",
                "is_real_venue": True,
                "nodes": [
                    {"id": "Lobby", "zone": "Entry Plaza"},
                    {"id": "Hall", "zone": "Concourse South"},
                ],
                "edges": [
                    {
                        "from": "Lobby",
                        "to": "Hall",
                        "distance_m": 60,
                        "corridor_zone": "Concourse South",
                        "include_endpoint_zones": False,
                    }
                ],
            },
        }
        result, code = run_advisor(payload, include_timestamp=False)
        self.assertEqual(code, 0)
        route = result["response"]["route"]
        self.assertEqual(route["topology_type"], "user_supplied")
        self.assertTrue(route["is_real_venue"])
        self.assertEqual(route["summary"], "Lobby → Hall")
        self.assertEqual(route["distance_m"], 60.0)


if __name__ == "__main__":
    unittest.main()
