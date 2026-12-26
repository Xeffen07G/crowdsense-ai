"""Queue wait-time estimation with explicit throughput & heuristic assumptions."""

from __future__ import annotations

import math
from typing import Any

from schemas import QUEUE_LENGTH_DEFINITION

TIER_WAIT_MODELS: dict[str, tuple[int, tuple[int, int]]] = {
    "low": (3, (2, 4)),
    "medium": (7, (5, 8)),
    "high": (13, (10, 15)),
}


def get_phase_modifier(service_type: str, event_phase: str | None) -> int:
    if event_phase == "halftime" and service_type == "food":
        return 3
    if event_phase == "post-event" and service_type == "gate":
        return 5
    return 0


def estimate_single_service_point(
    sp_name: str,
    sp_meta: dict[str, Any],
    zone_report: dict[str, dict[str, Any]],
    queue_lengths: dict[str, int],
    throughput_overrides: dict[str, float],
    event_phase: str | None,
) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    service_type = sp_meta["service_type"]
    zone_name = sp_meta["zone"]
    zone_entry = zone_report.get(zone_name)
    crowd_level = zone_entry["level"] if zone_entry else "unknown"

    throughput = throughput_overrides.get(sp_name, sp_meta.get("throughput_per_hour"))
    modifier = get_phase_modifier(service_type, event_phase)

    if sp_name in queue_lengths:
        qlen = int(queue_lengths[sp_name])
        if throughput is not None and throughput > 0:
            base_minutes = (qlen / float(throughput)) * 60.0
            base_low = max(0, math.floor(base_minutes * 0.85))
            base_high = math.ceil(base_minutes * 1.15)
            final_minutes = round(base_minutes) + modifier
            range_minutes = [base_low + modifier, base_high + modifier]
            return (
                {
                    "status": "computed",
                    "service_point": sp_name,
                    "queue_length_ahead": qlen,
                    "throughput_per_hour": float(throughput),
                    "estimation_method": "throughput_formula",
                    "base_estimated_minutes": round(base_minutes, 1),
                    "phase_modifier_minutes": modifier,
                    "estimated_minutes": final_minutes,
                    "range_minutes": range_minutes,
                    "range_note": (
                        "±15% heuristic band applied to base estimate, then phase modifier "
                        "added to both the estimate and range bounds (assumption, not measured accuracy)."
                    ),
                    "crowd_level": crowd_level,
                    "data_origin": "user_supplied",
                },
                warnings,
            )
        warnings.append(
            f"Queue length was provided for '{sp_name}', but numeric throughput is unavailable. "
            "Cannot apply throughput formula."
        )

    if zone_entry is not None:
        base_est, (tier_low, tier_high) = TIER_WAIT_MODELS[crowd_level]
        data_origin = (
            "simulated_scenario_profile"
            if zone_entry["data_origin"] == "simulated_scenario_profile"
            else "derived_from_user_occupancy"
        )
        return (
            {
                "status": "computed",
                "service_point": sp_name,
                "queue_length_ahead": queue_lengths.get(sp_name),
                "throughput_per_hour": float(throughput) if throughput is not None else None,
                "estimation_method": "density_tier_rough_estimate",
                "base_estimated_minutes": float(base_est),
                "phase_modifier_minutes": modifier,
                "estimated_minutes": base_est + modifier,
                "range_minutes": [tier_low + modifier, tier_high + modifier],
                "range_note": (
                    "Rough density-tier heuristic range with phase modifier added to "
                    "base estimate and both range bounds (not a queue measurement)."
                ),
                "crowd_level": crowd_level,
                "data_origin": data_origin,
            },
            warnings,
        )

    warnings.append(
        f"Wait-time estimate unavailable for '{sp_name}': neither queue length with valid "
        "throughput nor zone occupancy data is available."
    )
    return (
        {
            "status": "unavailable",
            "service_point": sp_name,
            "queue_length_ahead": queue_lengths.get(sp_name),
            "throughput_per_hour": float(throughput) if throughput is not None else None,
            "estimation_method": "unavailable",
            "base_estimated_minutes": None,
            "phase_modifier_minutes": modifier,
            "estimated_minutes": None,
            "range_minutes": None,
            "range_note": None,
            "crowd_level": "unknown",
            "data_origin": "unavailable",
        },
        warnings,
    )


def estimate_queues(
    service_points: dict[str, dict[str, Any]],
    zone_report: dict[str, dict[str, Any]],
    service_type: str | None,
    queue_lengths: dict[str, int],
    throughput_overrides: dict[str, float],
    event_phase: str | None,
    destination: str | None = None,
) -> tuple[dict[str, Any], list[str], str]:
    """Estimate wait times for matching service points and rank alternatives."""
    warnings: list[str] = []

    if service_type is None and destination in service_points:
        service_type = service_points[destination]["service_type"]

    candidates: list[str] = []
    if service_type is not None:
        candidates = sorted(
            name for name, meta in service_points.items() if meta["service_type"] == service_type
        )
    elif queue_lengths:
        candidates = sorted(queue_lengths.keys())

    if not candidates:
        return (
            {
                "status": "skipped",
                "service_point": None,
                "queue_length_definition": QUEUE_LENGTH_DEFINITION,
                "queue_length_ahead": None,
                "throughput_per_hour": None,
                "estimation_method": "skipped",
                "base_estimated_minutes": None,
                "phase_modifier_minutes": 0,
                "estimated_minutes": None,
                "range_minutes": None,
                "range_note": None,
                "crowd_level": "unknown",
                "data_origin": "not_computed",
                "ranked_alternatives": [],
            },
            warnings,
            "user_supplied" if queue_lengths else "missing",
        )

    evaluated: list[dict[str, Any]] = []
    for sp_name in candidates:
        res, sp_warnings = estimate_single_service_point(
            sp_name=sp_name,
            sp_meta=service_points[sp_name],
            zone_report=zone_report,
            queue_lengths=queue_lengths,
            throughput_overrides=throughput_overrides,
            event_phase=event_phase,
        )
        evaluated.append(res)
        warnings.extend(sp_warnings)

    # Sort: computed first (lowest estimated_minutes), then unavailable
    evaluated.sort(
        key=lambda item: (
            0 if item["status"] == "computed" else 1,
            item["estimated_minutes"] if item["estimated_minutes"] is not None else 999999,
            item["service_point"],
        )
    )

    best = evaluated[0]
    ranked = [
        {
            "service_point": item["service_point"],
            "estimation_method": item["estimation_method"],
            "base_estimated_minutes": item["base_estimated_minutes"],
            "phase_modifier_minutes": item["phase_modifier_minutes"],
            "estimated_minutes": item["estimated_minutes"],
            "range_minutes": item["range_minutes"],
            "data_origin": item["data_origin"],
        }
        for item in evaluated
    ]

    if queue_lengths:
        if all(name in queue_lengths for name in candidates):
            q_prov = "user_supplied"
        else:
            q_prov = "partial_user_supplied"
    else:
        q_prov = "missing"

    result = dict(best)
    result["queue_length_definition"] = QUEUE_LENGTH_DEFINITION
    result["ranked_alternatives"] = ranked
    return result, warnings, q_prov
