"""Deterministic crowd density calculation with strict data provenance."""

from __future__ import annotations

from typing import Any

TREND_DEADBAND_PCT = 2.0
HIGH_DENSITY_ALERT_THRESHOLD = 85.0


def classify_tier(percentage: float) -> str:
    if percentage < 40.0:
        return "low"
    if percentage <= 70.0:
        return "medium"
    return "high"


def compute_trend(
    current_pct: float,
    previous_count: int | None,
    capacity: int,
) -> str:
    if previous_count is None:
        return "unknown"
    previous_pct = round((previous_count / capacity) * 100.0, 1)
    delta = current_pct - previous_pct
    if delta > TREND_DEADBAND_PCT:
        return "increasing"
    if delta < -TREND_DEADBAND_PCT:
        return "decreasing"
    return "stable"


def analyze_crowd_density(
    zones: dict[str, dict[str, Any]],
    zone_counts: dict[str, int],
    previous_zone_counts: dict[str, int],
    mode: str,
    event_phase: str | None,
    scenario_profiles: dict[str, dict[str, float]] | None = None,
) -> tuple[dict[str, Any], list[str], str]:
    """Compute zone-level and overall crowd density.

    Returns (crowd_level_dict, warnings, provenance_label).
    - Never clamps occupancy percentage to 100%.
    - Never silently fills missing zones in 'supplied_data' mode.
    - Uses scenario profiles ONLY when mode == 'simulation'.
    """
    warnings: list[str] = []
    zone_report: dict[str, dict[str, Any]] = {}
    missing_zones: list[str] = []
    congestion_warnings: list[dict[str, Any]] = []

    supplied_count = 0
    simulated_count = 0
    total_count_sum = 0
    total_capacity_sum = 0

    profile: dict[str, float] = {}
    if mode == "simulation" and event_phase and scenario_profiles:
        profile = scenario_profiles.get(event_phase, {})

    for zone_name, zone_meta in zones.items():
        capacity = int(zone_meta["capacity"])
        if capacity <= 0:
            raise ValueError(f"Zone '{zone_name}' must have positive capacity.")

        if zone_name in zone_counts:
            count = int(zone_counts[zone_name])
            origin = "user_supplied"
            supplied_count += 1
        elif mode == "simulation" and zone_name in profile:
            count = int(round(capacity * float(profile[zone_name])))
            origin = "simulated_scenario_profile"
            simulated_count += 1
        else:
            missing_zones.append(zone_name)
            continue

        # Never clamp percentages above 100%
        pct = round((count / capacity) * 100.0, 1)
        over_capacity = pct > 100.0
        level = classify_tier(pct)
        prev_count = previous_zone_counts.get(zone_name)
        trend = compute_trend(pct, prev_count, capacity) if origin == "user_supplied" else "unknown"

        zone_report[zone_name] = {
            "count": count,
            "capacity": capacity,
            "percentage": pct,
            "over_capacity": over_capacity,
            "level": level,
            "trend": trend,
            "data_origin": origin,
        }

        total_count_sum += count
        total_capacity_sum += capacity

        if over_capacity:
            congestion_warnings.append(
                {
                    "zone": zone_name,
                    "percentage": pct,
                    "type": "over_capacity",
                    "message": (
                        f"{zone_name} is at {pct:.1f}% of listed capacity (>100%). "
                        "Threshold-based congestion indicator only — not a safety assessment."
                    ),
                }
            )
        elif pct > HIGH_DENSITY_ALERT_THRESHOLD:
            congestion_warnings.append(
                {
                    "zone": zone_name,
                    "percentage": pct,
                    "type": "high_density",
                    "message": (
                        f"{zone_name} is at {pct:.1f}% of listed capacity (>85%). "
                        "Threshold-based congestion indicator only — not a safety assessment."
                    ),
                }
            )

    total_zones = len(zones)
    observed_zones = len(zone_report)
    coverage_ratio = round(observed_zones / total_zones, 2) if total_zones else 0.0

    if observed_zones == 0:
        status = "unavailable"
        overall = "unknown"
        overall_pct = None
        provenance = "missing"
        warnings.append(
            "No zone occupancy data was supplied (and simulation mode was not requested). "
            "Crowd density could not be calculated."
        )
    else:
        overall_pct = round((total_count_sum / total_capacity_sum) * 100.0, 1)
        overall = classify_tier(overall_pct)
        if missing_zones:
            status = "partial"
            warnings.append(
                f"Partial occupancy coverage ({observed_zones}/{total_zones} zones). "
                f"Overall density reflects observed zones only. Missing: {', '.join(missing_zones)}."
            )
        else:
            status = "computed"

        if supplied_count > 0 and simulated_count > 0:
            provenance = "mixed_user_and_simulated"
            warnings.append(
                "Simulation mode filled missing zones using an illustrative scenario profile; "
                "simulated values are tagged 'simulated_scenario_profile' and are not measured data."
            )
        elif simulated_count > 0:
            provenance = "simulated_scenario_profile"
            warnings.append(
                f"All occupancy values were generated from the illustrative '{event_phase}' "
                "scenario profile (simulation mode) and are not supplied or measured data."
            )
        elif missing_zones:
            provenance = "partial_user_supplied"
        else:
            provenance = "user_supplied"

    is_simulated = simulated_count > 0
    result = {
        "status": status,
        "overall": overall,
        "density_percentage": overall_pct,
        "coverage_ratio": coverage_ratio,
        "is_simulated": is_simulated,
        "zone_report": zone_report,
        "missing_zones": missing_zones,
        "congestion_warnings": congestion_warnings,
    }
    return result, warnings, provenance
