"""Synchronization, reproducibility, and behavioral parity tests for v1.2.0."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = SKILL_ROOT / "src"
SCRIPTS_DIR = SKILL_ROOT / "scripts"
TOOLS_DIR = SKILL_ROOT / "tools"
VENUE_MODEL_PATH = SKILL_ROOT / "references" / "venue-model.json"

sys.path.insert(0, str(SRC_DIR))
sys.path.insert(0, str(TOOLS_DIR))

from advise import run_advisor
from build import DATA_MARKER, build_all_scripts
from crowd_density import HIGH_DENSITY_ALERT_THRESHOLD, TREND_DEADBAND_PCT
from package import build_zip, validate_zip
from queue_estimator import TIER_WAIT_MODELS
from schemas import DEFAULT_LIMITATIONS, SCHEMA_VERSION


def _extract_embedded(script_path: Path) -> dict:
    text = script_path.read_text(encoding="utf-8")
    start = text.index(DATA_MARKER) + len(DATA_MARKER)
    end = text.index("'''", start)
    return json.loads(text[start:end])


class TestSyncAndBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.venue = json.loads(VENUE_MODEL_PATH.read_text(encoding="utf-8"))

    def test_build_check_passes(self):
        proc = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "build.py"), "--check"],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"build.py --check failed: {proc.stderr}")

    def test_build_is_deterministic_across_runs(self):
        first = build_all_scripts(self.venue)
        second = build_all_scripts(self.venue)
        self.assertEqual(first, second)

    def test_embedded_data_matches_venue_model(self):
        s1 = _extract_embedded(SCRIPTS_DIR / "validate_input.py")
        s2 = _extract_embedded(SCRIPTS_DIR / "analyze_crowd_queue.py")
        s3 = _extract_embedded(SCRIPTS_DIR / "route_and_advise.py")

        self.assertEqual(s1["zones"], self.venue["zones"])
        self.assertEqual(s2["zones"], self.venue["zones"])
        self.assertEqual(s1["service_points"], self.venue["service_points"])
        self.assertEqual(s2["service_points"], self.venue["service_points"])
        self.assertEqual(s2["scenario_profiles"], self.venue["scenario_profiles"])
        self.assertEqual(s3["nodes"], self.venue["nodes"])
        self.assertEqual(s3["edges"], self.venue["edges"])
        self.assertEqual(s3["walk_speed_mps"], self.venue["walk_speed_mps"])
        self.assertEqual(s3["topology_type"], self.venue["topology_type"])
        self.assertEqual(s3["is_real_venue"], self.venue["is_real_venue"])

    def test_thresholds_and_constants_synced(self):
        s2_text = (SCRIPTS_DIR / "analyze_crowd_queue.py").read_text(encoding="utf-8")
        s3_text = (SCRIPTS_DIR / "route_and_advise.py").read_text(encoding="utf-8")
        self.assertIn(f"HIGH_DENSITY_ALERT_THRESHOLD = {HIGH_DENSITY_ALERT_THRESHOLD}", s2_text)
        self.assertIn(f"TREND_DEADBAND_PCT = {TREND_DEADBAND_PCT}", s2_text)
        self.assertIn(f"SCHEMA_VERSION = '{SCHEMA_VERSION}'", s3_text)
        for key in TIER_WAIT_MODELS:
            self.assertIn(f"'{key}'", s2_text)
        for lim in DEFAULT_LIMITATIONS:
            self.assertIn(lim, s3_text)

    def test_exact_behavioral_parity_src_vs_generated_pipeline(self):
        scenarios = [
            {"query": "No data check"},
            {
                "query": "Route around North",
                "origin": "Section A",
                "destination": "Main Gate",
                "zone_counts": {"Concourse North": 1800, "Concourse South": 500},
            },
            {
                "query": "Halftime simulation with food",
                "mode": "simulation",
                "event_phase": "halftime",
                "origin": "Section A",
                "destination": "Food Court Beta",
                "service_type": "food",
                "queue_lengths": {"Food Court Alpha": 14, "Food Court Beta": 6},
            },
            {
                "query": "Invalid node",
                "origin": "Gate Z",
            },
        ]
        for payload in scenarios:
            src_out, src_code = run_advisor(payload, include_timestamp=False)
            raw = json.dumps(payload)
            p1 = subprocess.run([sys.executable, str(SCRIPTS_DIR / "validate_input.py"), "--no-timestamp"], input=raw, text=True, capture_output=True, check=False)
            p2 = subprocess.run([sys.executable, str(SCRIPTS_DIR / "analyze_crowd_queue.py")], input=p1.stdout, text=True, capture_output=True, check=False)
            p3 = subprocess.run([sys.executable, str(SCRIPTS_DIR / "route_and_advise.py")], input=p2.stdout, text=True, capture_output=True, check=False)
            self.assertEqual(p3.returncode, src_code)
            self.assertEqual(json.loads(p3.stdout), src_out)

    def test_reproducible_zip_build_and_validation(self):
        with tempfile.TemporaryDirectory() as td:
            z1 = Path(td) / "build1.zip"
            z2 = Path(td) / "build2.zip"
            build_zip(z1)
            build_zip(z2)
            s1 = validate_zip(z1)
            s2 = validate_zip(z2)
            self.assertEqual(s1["sha256"], s2["sha256"])
            self.assertEqual(s1["files"], s2["files"])
            self.assertIn("SKILL.md", s1["files"])


if __name__ == "__main__":
    unittest.main()
