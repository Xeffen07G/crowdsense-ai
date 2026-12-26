"""Contextual rule-based recommendations grounded strictly in computed results."""

from __future__ import annotations

from typing import Any


def generate_recommendation(
    crowd_level: dict[str, Any],
    route: dict[str, Any],
    wait_time: dict[str, Any],
    event_phase: str | None,
    mode: str,
) -> dict[str, Any]:
    notes: list[str] = []
    if mode == "simulation" or crowd_level.get("is_simulated"):
        notes.append(
            "Contains illustrative values from explicit simulation mode — not supplied or measured data."
        )

    congestion_warnings = crowd_level.get("congestion_warnings", [])
    if congestion_warnings:
        top = sorted(congestion_warnings, key=lambda w: w["percentage"], reverse=True)[0]
        primary = (
            f"High congestion threshold reached in {top['zone']} ({top['percentage']:.1f}% of listed capacity). "
            "Prefer lower-density corridors or delay movement if non-urgent."
        )
        if route.get("congestion_avoided") and route.get("summary"):
            secondary = (
                f"Suggested detour: {route['summary']} (avoids {', '.join(route['avoided_zones'])})."
            )
        else:
            secondary = (
                "Threshold-based congestion indicator only — follow official venue staff guidance for safety decisions."
            )
        return {
            "primary": primary,
            "secondary": secondary,
            "category": "congestion_advisory",
            "urgency": "high",
            "notes": notes,
        }

    if crowd_level["status"] == "unavailable" and wait_time["status"] in ("unavailable", "skipped"):
        return {
            "primary": "Insufficient occupancy and queue data to evaluate crowd conditions or wait times.",
            "secondary": (
                "Provide zone_counts and/or queue_lengths for data-backed results, "
                "or explicitly set mode='simulation' with an event_phase for an illustrative scenario."
            ),
            "category": "data_needed",
            "urgency": "low",
            "notes": notes,
        }

    if wait_time["status"] == "computed" and wait_time.get("service_point"):
        ranked = [r for r in wait_time.get("ranked_alternatives", []) if r["estimated_minutes"] is not None]
        best = wait_time["service_point"]
        est = wait_time["estimated_minutes"]
        if len(ranked) >= 2 and ranked[1]["estimated_minutes"] is not None:
            alt = ranked[1]
            diff = alt["estimated_minutes"] - est
            if diff > 0:
                primary = (
                    f"{best} has the shortest estimated wait (~{est} min, {diff} min faster than {alt['service_point']})."
                )
            else:
                primary = f"{best} is estimated at ~{est} min (tied with {alt['service_point']})."
        else:
            primary = f"Estimated wait at {best} is ~{est} min ({wait_time['estimation_method']})."

        if route.get("status") == "computed" and route.get("summary"):
            secondary = f"Route: {route['summary']} (~{route['estimated_walk_minutes']} min walk)."
        elif event_phase == "during":
            secondary = "Mid-event periods can change quickly before breaks; re-check if your plans shift."
        else:
            secondary = "Confirm posted wait times on site, as queue estimates do not account for live interruptions."

        urgency = "medium" if crowd_level["overall"] == "medium" else ("high" if crowd_level["overall"] == "high" else "low")
        return {
            "primary": primary,
            "secondary": secondary,
            "category": "dining" if best.startswith("Food Court") else "timing",
            "urgency": urgency,
            "notes": notes,
        }

    if route.get("routing_mode") == "baseline_distance_only":
        return {
            "primary": f"Baseline shortest-distance route: {route['summary']} ({route['distance_m']}m).",
            "secondary": "No occupancy data was available to evaluate congestion; supply zone_counts to enable crowd-aware rerouting.",
            "category": "data_needed",
            "urgency": "low",
            "notes": notes,
        }

    if crowd_level["overall"] == "low":
        return {
            "primary": "Observed zones are currently at low occupancy (<40% of listed capacity).",
            "secondary": "Good opportunity to move between sections or visit service areas before peak periods.",
            "category": "exploration",
            "urgency": "low",
            "notes": notes,
        }

    return {
        "primary": f"Observed zones are at {crowd_level['overall']} occupancy ({crowd_level['density_percentage']}%).",
        "secondary": "Provide origin/destination or queue_lengths for route and wait-time details.",
        "category": "comfort",
        "urgency": "medium" if crowd_level["overall"] == "medium" else "high",
        "notes": notes,
    }
