"""Weighted Dijkstra route optimizer using corridor_zone as primary penalty source."""

from __future__ import annotations

import heapq
from typing import Any

HIGH_ALERT_THRESHOLD = 85.0


def density_multiplier(zone_entry: dict[str, Any]) -> float:
    level = zone_entry["level"]
    pct = float(zone_entry["percentage"])
    if level == "low":
        return 1.0
    if level == "medium":
        return 1.35
    if pct > HIGH_ALERT_THRESHOLD:
        return 3.5
    return 2.2


def relevant_zones_for_edge(
    edge: dict[str, Any],
    node_zone_map: dict[str, str | None],
) -> list[str]:
    """Return zones allowed to penalize this edge.

    Uses `corridor_zone` primarily. Endpoint node zones are included ONLY when
    the venue graph explicitly sets `"include_endpoint_zones": true` on the edge.
    """
    zones: list[str] = []
    corridor_zone = edge.get("corridor_zone")
    if corridor_zone:
        zones.append(corridor_zone)

    if edge.get("include_endpoint_zones") is True:
        for endpoint in (edge["from"], edge["to"]):
            ez = node_zone_map.get(endpoint)
            if ez and ez not in zones:
                zones.append(ez)
    return zones


def edge_cost(
    edge: dict[str, Any],
    node_zone_map: dict[str, str | None],
    zone_report: dict[str, dict[str, Any]],
    use_crowd_penalties: bool,
) -> tuple[float, list[str], list[str], list[str]]:
    """Return (effective_cost, observed_zones, unobserved_zones, high_zones)."""
    dist = float(edge["distance_m"])
    rel_zones = relevant_zones_for_edge(edge, node_zone_map)
    observed: list[str] = []
    unobserved: list[str] = []
    high_zones: list[str] = []
    mult = 1.0

    for z in rel_zones:
        entry = zone_report.get(z)
        if entry is None:
            unobserved.append(z)
            continue
        observed.append(z)
        if entry["level"] == "high":
            high_zones.append(z)
        if use_crowd_penalties:
            mult = max(mult, density_multiplier(entry))

    return dist * mult, observed, unobserved, high_zones


def dijkstra(
    origin: str,
    destination: str,
    adjacency: dict[str, list[tuple[str, dict[str, Any]]]],
    node_zone_map: dict[str, str | None],
    zone_report: dict[str, dict[str, Any]],
    use_crowd_penalties: bool,
) -> tuple[list[str] | None, float, list[dict[str, Any]]]:
    """Run Dijkstra's algorithm. Returns (node_path, raw_distance_m, edge_infos)."""
    heap: list[tuple[float, float, str, list[str], list[dict[str, Any]]]] = [
        (0.0, 0.0, origin, [origin], [])
    ]
    best_cost: dict[str, float] = {}

    while heap:
        cost, raw_dist, node, path, edge_infos = heapq.heappop(heap)
        if node in best_cost and cost >= best_cost[node]:
            continue
        best_cost[node] = cost

        if node == destination:
            return path, raw_dist, edge_infos

        for neighbor, edge in adjacency.get(node, []):
            w, obs, unobs, high_z = edge_cost(edge, node_zone_map, zone_report, use_crowd_penalties)
            next_cost = cost + w
            if neighbor in best_cost and next_cost >= best_cost[neighbor]:
                continue
            info = {
                "from": node,
                "to": neighbor,
                "distance_m": float(edge["distance_m"]),
                "observed_zones": obs,
                "unobserved_zones": unobs,
                "high_zones": high_z,
            }
            heapq.heappush(heap, (next_cost, raw_dist + float(edge["distance_m"]), neighbor, path + [neighbor], edge_infos + [info]))

    return None, 0.0, []


def optimize_route(
    origin: str | None,
    destination: str | None,
    venue_model: dict[str, Any],
    zone_report: dict[str, dict[str, Any]],
    mode: str,
) -> tuple[dict[str, Any], list[str]]:
    """Compute baseline vs. density-weighted shortest path with clear provenance."""
    warnings: list[str] = []
    topology_type = venue_model.get("topology_type", "synthetic_example")
    is_real_venue = bool(venue_model.get("is_real_venue", False))

    if not origin or not destination:
        return (
            {
                "status": "skipped",
                "routing_mode": "skipped",
                "topology_type": topology_type,
                "is_real_venue": is_real_venue,
                "summary": None,
                "steps": [],
                "distance_m": None,
                "estimated_walk_minutes": None,
                "congestion_avoided": False,
                "avoided_zones": [],
                "unobserved_zones_on_route": [],
                "data_origin": "not_computed",
            },
            warnings,
        )

    if origin == destination:
        return (
            {
                "status": "computed",
                "routing_mode": "baseline_distance_only" if not zone_report else "crowd_weighted_same_as_baseline",
                "topology_type": topology_type,
                "is_real_venue": is_real_venue,
                "summary": f"{origin} (already at destination)",
                "steps": [f"You are already at {origin}."],
                "distance_m": 0.0,
                "estimated_walk_minutes": 0,
                "congestion_avoided": False,
                "avoided_zones": [],
                "unobserved_zones_on_route": [],
                "data_origin": "distance_only_no_crowd_data" if not zone_report else _route_origin(zone_report, mode, len(venue_model.get("zones", {}))),
            },
            warnings,
        )

    node_zone_map: dict[str, str | None] = {
        n["id"]: n.get("zone") for n in venue_model.get("nodes", [])
    }
    adjacency: dict[str, list[tuple[str, dict[str, Any]]]] = {nid: [] for nid in node_zone_map}
    for edge in venue_model.get("edges", []):
        adjacency.setdefault(edge["from"], []).append((edge["to"], edge))
        adjacency.setdefault(edge["to"], []).append((edge["from"], edge))

    baseline_path, baseline_dist, baseline_infos = dijkstra(
        origin, destination, adjacency, node_zone_map, zone_report, use_crowd_penalties=False
    )
    if baseline_path is None:
        warnings.append(f"No valid route found between '{origin}' and '{destination}' in the venue graph.")
        return (
            {
                "status": "unreachable",
                "routing_mode": "unreachable",
                "topology_type": topology_type,
                "is_real_venue": is_real_venue,
                "summary": None,
                "steps": [],
                "distance_m": None,
                "estimated_walk_minutes": None,
                "congestion_avoided": False,
                "avoided_zones": [],
                "unobserved_zones_on_route": [],
                "data_origin": "not_computed",
            },
            warnings,
        )

    weighted_path, weighted_dist, weighted_infos = dijkstra(
        origin, destination, adjacency, node_zone_map, zone_report, use_crowd_penalties=True
    )
    assert weighted_path is not None

    any_observed_on_graph = bool(zone_report)
    baseline_high = sorted({z for info in baseline_infos for z in info["high_zones"]})
    weighted_high = sorted({z for info in weighted_infos for z in info["high_zones"]})
    unobserved_on_route = sorted({z for info in weighted_infos for z in info["unobserved_zones"]})

    avoided_zones: list[str] = []
    congestion_avoided = False

    if not any_observed_on_graph:
        routing_mode = "baseline_distance_only"
        chosen_path = baseline_path
        chosen_dist = baseline_dist
        chosen_infos = baseline_infos
        data_origin = "distance_only_no_crowd_data"
        warnings.append(
            "Ordinary shortest-path by distance — no crowd/congestion data was available to evaluate detours."
        )
    else:
        data_origin = _route_origin(zone_report, mode, len(venue_model.get("zones", {})))
        if weighted_path != baseline_path and any(z not in weighted_high for z in baseline_high):
            routing_mode = "crowd_weighted_rerouted"
            congestion_avoided = True
            avoided_zones = [z for z in baseline_high if z not in weighted_high]
            chosen_path = weighted_path
            chosen_dist = weighted_dist
            chosen_infos = weighted_infos
        elif weighted_high:
            routing_mode = "crowd_weighted_all_congested"
            chosen_path = weighted_path
            chosen_dist = weighted_dist
            chosen_infos = weighted_infos
            warnings.append(
                f"All valid routes pass through high-density zone(s): {', '.join(weighted_high)}. "
                "Consider waiting 5-10 minutes if travel is non-urgent."
            )
        else:
            routing_mode = "crowd_weighted_same_as_baseline"
            chosen_path = weighted_path
            chosen_dist = weighted_dist
            chosen_infos = weighted_infos

        if unobserved_on_route:
            warnings.append(
                f"Route passes through zone(s) without occupancy data: {', '.join(unobserved_on_route)}. "
                "Unobserved edges were weighted by distance only."
            )

    walk_speed = float(venue_model.get("walk_speed_mps", 1.2))
    walk_minutes = max(1, round((chosen_dist / walk_speed) / 60.0))

    steps = [
        f"Go from {info['from']} to {info['to']} ({int(round(info['distance_m']))}m)"
        for info in chosen_infos
    ]
    summary = " → ".join(chosen_path)

    return (
        {
            "status": "computed",
            "routing_mode": routing_mode,
            "topology_type": topology_type,
            "is_real_venue": is_real_venue,
            "summary": summary,
            "steps": steps,
            "distance_m": round(chosen_dist, 1),
            "estimated_walk_minutes": walk_minutes,
            "congestion_avoided": congestion_avoided,
            "avoided_zones": avoided_zones,
            "unobserved_zones_on_route": unobserved_on_route,
            "data_origin": data_origin,
        },
        warnings,
    )


def _route_origin(zone_report: dict[str, dict[str, Any]], mode: str, total_zones: int) -> str:
    origins = {entry["data_origin"] for entry in zone_report.values()}
    if origins == {"simulated_scenario_profile"}:
        return "simulated_scenario_profile"
    if "simulated_scenario_profile" in origins:
        return "partial_user_supplied"
    if mode == "supplied_data" and len(zone_report) < total_zones:
        return "partial_user_supplied"
    return "user_supplied"
