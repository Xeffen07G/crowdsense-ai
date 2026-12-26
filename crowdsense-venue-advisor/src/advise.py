#!/usr/bin/env python3
"""CLI entrypoint for CrowdSense Venue Advisor (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Allow running directly as `python scripts/advise.py` or imported as a module.
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from crowd_density import analyze_crowd_density
from queue_estimator import estimate_queues
from recommendations import generate_recommendation
from route_optimizer import optimize_route
from schemas import (
    DEFAULT_LIMITATIONS,
    DEFAULT_VENUE_PATH,
    SCHEMA_VERSION,
    build_invalid_input_response,
    load_venue_model,
    make_error,
    utc_now_iso,
    validate_request,
)


def run_advisor(
    payload: Any,
    venue_model: dict[str, Any] | None = None,
    include_timestamp: bool = True,
) -> tuple[dict[str, Any], int]:
    """Execute the full deterministic advisor pipeline. Returns (response_dict, exit_code)."""
    base_venue = venue_model if venue_model is not None else load_venue_model(DEFAULT_VENUE_PATH)
    normalized, errors, effective_venue = validate_request(payload, base_venue)

    if errors or normalized is None:
        raw_mode = payload.get("mode") if isinstance(payload, dict) else None
        raw_query = payload.get("query") if isinstance(payload, dict) else None
        err_resp = build_invalid_input_response(
            errors=errors,
            venue_model=effective_venue,
            mode=raw_mode if isinstance(raw_mode, str) else None,
            query=raw_query if isinstance(raw_query, str) else None,
            include_timestamp=include_timestamp,
        )
        return err_resp, 2

    mode = normalized["mode"]
    event_phase = normalized["event_phase"]

    crowd_level, crowd_warnings, crowd_prov = analyze_crowd_density(
        zones=effective_venue.get("zones", {}),
        zone_counts=normalized["zone_counts"],
        previous_zone_counts=normalized["previous_zone_counts"],
        mode=mode,
        event_phase=event_phase,
        scenario_profiles=effective_venue.get("scenario_profiles"),
    )

    route, route_warnings = optimize_route(
        origin=normalized["origin"],
        destination=normalized["destination"],
        venue_model=effective_venue,
        zone_report=crowd_level["zone_report"],
        mode=mode,
    )

    wait_time, queue_warnings, queue_prov = estimate_queues(
        service_points=effective_venue.get("service_points", {}),
        zone_report=crowd_level["zone_report"],
        service_type=normalized["service_type"],
        queue_lengths=normalized["queue_lengths"],
        throughput_overrides=normalized["throughput_overrides"],
        event_phase=event_phase,
        destination=normalized["destination"],
    )

    recommendation = generate_recommendation(
        crowd_level=crowd_level,
        route=route,
        wait_time=wait_time,
        event_phase=event_phase,
        mode=mode,
    )

    all_warnings = crowd_warnings + route_warnings + queue_warnings
    assumptions: list[str] = [
        "Food Court Alpha (900) and Food Court Beta (600) split the 1,500 combined 'Food Court Area' from crowd_agent.txt."
    ]
    if effective_venue.get("topology_type") == "synthetic_example":
        assumptions.append(
            "Routing uses an example synthetic stadium topology (not a real venue map) with walk_speed_mps=1.2."
        )
    if wait_time.get("estimation_method") == "throughput_formula":
        assumptions.append(
            "Queue formula assumes steady FIFO single-line service at the stated throughput_per_hour with a ±15% heuristic base range."
        )
    if wait_time.get("phase_modifier_minutes", 0) > 0:
        assumptions.append(
            f"Event-phase modifier (+{wait_time['phase_modifier_minutes']} min) is a documented heuristic assumption added to base estimate and range bounds."
        )
    if crowd_level["is_simulated"]:
        assumptions.append(
            f"Missing zone counts were populated from the illustrative '{event_phase}' scenario profile because mode='simulation' was explicitly requested."
        )

    response = {
        "status": "ok",
        "mode": mode,
        "is_simulated": bool(crowd_level["is_simulated"]),
        "query": normalized["query"],
        "intent": normalized["intent"],
        "stages_executed": [
            "validate",
            "crowd_density",
            "route_optimizer",
            "queue_estimator",
            "recommendations",
        ],
        "warnings": all_warnings,
        "response": {
            "crowd_level": crowd_level,
            "route": route,
            "wait_time": wait_time,
            "recommendation": recommendation,
        },
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "generated_at": utc_now_iso(include_timestamp),
            "execution_path": "python_script",
            "live_sensor_data": False,
            "is_estimate": True,
            "provenance": {
                "zone_counts": crowd_prov,
                "queue_lengths": queue_prov,
                "venue_topology": effective_venue.get("topology_type", "synthetic_example"),
            },
            "assumptions": assumptions,
            "limitations": list(DEFAULT_LIMITATIONS),
        },
    }
    return response, 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="CrowdSense Venue Advisor — deterministic crowd, queue & route CLI."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Path to input JSON file. Reads stdin when omitted.",
    )
    parser.add_argument(
        "--venue",
        type=Path,
        default=None,
        help="Optional path to custom venue-model JSON overriding the synthetic example topology.",
    )
    parser.add_argument(
        "--no-timestamp",
        action="store_true",
        help="Set meta.generated_at to null for deterministic output comparisons.",
    )
    args = parser.parse_args(argv)

    venue_model = load_venue_model(args.venue) if args.venue else load_venue_model(DEFAULT_VENUE_PATH)

    try:
        raw_text = args.input.read_text(encoding="utf-8") if args.input else sys.stdin.read()
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        err_resp = build_invalid_input_response(
            errors=[
                make_error(
                    "INVALID_JSON",
                    "$",
                    raw_text[:200] if isinstance(raw_text, str) else None,
                    f"Failed to parse JSON input: {exc}",
                )
            ],
            venue_model=venue_model,
            include_timestamp=not args.no_timestamp,
        )
        print(json.dumps(err_resp, indent=2))
        return 2

    result, code = run_advisor(
        payload,
        venue_model=venue_model,
        include_timestamp=not args.no_timestamp,
    )
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
