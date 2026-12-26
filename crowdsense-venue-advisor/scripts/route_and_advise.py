#!/usr/bin/env python3
"""Standalone Stage 2 CLI: Weighted Dijkstra routing & contextual recommendations.

- Python 3.9+ standard library only; zero sibling imports; runs from any temp dir.
- Consumes Stage 1 JSON from `analyze_venue.py` (passes `invalid_input` straight through).
- Exit 0 on ok, exit 2 on invalid_input.
"""
from __future__ import annotations

import argparse, heapq, json, sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
HIGH_ALERT_THRESHOLD = 85.0
DEFAULT_LIMITATIONS = [
    "No live sensor, camera, GPS, Wi-Fi, or ticketing feed is connected; all outputs are estimates.",
    "Queue estimates assume steady FIFO service and do not model bursty arrivals, service interruptions, group orders, or live throughput changes.",
    "Phase modifiers (+3 min halftime food, +5 min post-event gate) and the ±15% range are heuristic assumptions, not measured statistical accuracy.",
    "Congestion warnings are occupancy-threshold indicators only and are not structural, fire, or crowd-safety assessments.",
]

# Embedded example synthetic topology (does not count toward Agensi's 20 KB logic guideline).
EMBEDDED_TOPOLOGY_JSON = r'''{"topology_type":"synthetic_example","is_real_venue":false,"walk_speed_mps":1.2,"nodes":[{"id":"Main Gate","zone":"Entry Plaza","level":"ground"},{"id":"North Gate","zone":"Entry Plaza","level":"ground"},{"id":"South Gate","zone":"Entry Plaza","level":"ground"},{"id":"East Gate","zone":"Entry Plaza","level":"ground"},{"id":"Merchandise Zone","zone":"Entry Plaza","level":"ground"},{"id":"First Aid Station","zone":"Concourse South","level":"concourse"},{"id":"VIP Lounge","zone":"VIP Lounge","level":"concourse"},{"id":"Concourse North","zone":"Concourse North","level":"concourse"},{"id":"Concourse South","zone":"Concourse South","level":"concourse"},{"id":"Section A","zone":"Section A","level":"seating"},{"id":"Section B","zone":"Section B","level":"seating"},{"id":"Section C","zone":"Section C","level":"seating"},{"id":"Section D","zone":"Section D","level":"seating"},{"id":"Food Court Alpha","zone":"Food Court Alpha","level":"concourse"},{"id":"Food Court Beta","zone":"Food Court Beta","level":"concourse"},{"id":"Restroom Block 1","zone":"Concourse North","level":"concourse"},{"id":"Restroom Block 2","zone":"Concourse North","level":"concourse"},{"id":"Restroom Block 3","zone":"Concourse South","level":"concourse"},{"id":"Restroom Block 4","zone":"Concourse South","level":"concourse"}],"edges":[{"from":"Main Gate","to":"Concourse North","distance_m":60,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"Main Gate","to":"Concourse South","distance_m":75,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Main Gate","to":"Merchandise Zone","distance_m":30,"corridor_zone":"Entry Plaza","include_endpoint_zones":false},{"from":"North Gate","to":"Concourse North","distance_m":40,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"South Gate","to":"Concourse South","distance_m":40,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"East Gate","to":"Concourse North","distance_m":70,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"East Gate","to":"Concourse South","distance_m":70,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Merchandise Zone","to":"Concourse South","distance_m":55,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Section A","to":"Concourse North","distance_m":35,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"Section A","to":"Concourse South","distance_m":55,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Section B","to":"Concourse North","distance_m":45,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"Section B","to":"Concourse South","distance_m":45,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Section C","to":"Concourse South","distance_m":35,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Section D","to":"Concourse South","distance_m":45,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Section D","to":"Concourse North","distance_m":55,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"Concourse North","to":"Food Court Alpha","distance_m":35,"corridor_zone":"Concourse North","include_endpoint_zones":true},{"from":"Concourse South","to":"Food Court Beta","distance_m":40,"corridor_zone":"Concourse South","include_endpoint_zones":true},{"from":"Concourse South","to":"Food Court Alpha","distance_m":85,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Concourse North","to":"Food Court Beta","distance_m":85,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"Concourse North","to":"Restroom Block 1","distance_m":25,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"Concourse North","to":"Restroom Block 2","distance_m":30,"corridor_zone":"Concourse North","include_endpoint_zones":false},{"from":"Concourse South","to":"Restroom Block 3","distance_m":25,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Concourse South","to":"Restroom Block 4","distance_m":30,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Concourse South","to":"First Aid Station","distance_m":35,"corridor_zone":"Concourse South","include_endpoint_zones":false},{"from":"Concourse North","to":"VIP Lounge","distance_m":50,"corridor_zone":"Concourse North","include_endpoint_zones":true},{"from":"Concourse South","to":"VIP Lounge","distance_m":65,"corridor_zone":"Concourse South","include_endpoint_zones":true}]}'''


def _edge_cost(edge: dict[str, Any], nz: dict[str, str | None], report: dict[str, Any], penalize: bool) -> tuple[float, list[str], list[str]]:
    rz: list[str] = []
    if edge.get("corridor_zone"):
        rz.append(edge["corridor_zone"])
    if edge.get("include_endpoint_zones") is True:
        for ep in (edge["from"], edge["to"]):
            ez = nz.get(ep)
            if ez and ez not in rz:
                rz.append(ez)
    unobs, high = [], []
    mult = 1.0
    for z in rz:
        ent = report.get(z)
        if ent is None:
            unobs.append(z)
            continue
        if ent["level"] == "high":
            high.append(z)
        if penalize:
            m = 1.0 if ent["level"] == "low" else (1.35 if ent["level"] == "medium" else (3.5 if ent["percentage"] > HIGH_ALERT_THRESHOLD else 2.2))
            mult = max(mult, m)
    return float(edge["distance_m"]) * mult, unobs, high


def _dijkstra(orig: str, dest: str, adj: dict[str, Any], nz: dict[str, str | None], report: dict[str, Any], penalize: bool):
    heap: list[tuple[float, float, str, list[str], list[dict[str, Any]]]] = [(0.0, 0.0, orig, [orig], [])]
    best: dict[str, float] = {}
    while heap:
        c, rd, node, path, infos = heapq.heappop(heap)
        if node in best and c >= best[node]:
            continue
        best[node] = c
        if node == dest:
            return path, rd, infos
        for nbr, e in adj.get(node, []):
            w, unobs, high = _edge_cost(e, nz, report, penalize)
            nc = c + w
            if nbr in best and nc >= best[nbr]:
                continue
            heapq.heappush(
                heap,
                (nc, rd + float(e["distance_m"]), nbr, path + [nbr], infos + [{"from": node, "to": nbr, "distance_m": float(e["distance_m"]), "unobserved": unobs, "high": high}]),
            )
    return None, 0.0, []


def _route_origin(report: dict[str, Any], mode: str, total_zones: int) -> str:
    origs = {e["data_origin"] for e in report.values()}
    if origs == {"simulated_scenario_profile"}:
        return "simulated_scenario_profile"
    if "simulated_scenario_profile" in origs or (mode == "supplied_data" and len(report) < total_zones):
        return "partial_user_supplied"
    return "user_supplied"


def _optimize_route(orig: str | None, dest: str | None, topo: dict[str, Any], report: dict[str, Any], mode: str, total_zones: int) -> tuple[dict[str, Any], list[str]]:
    tt, real = topo.get("topology_type", "synthetic_example"), bool(topo.get("is_real_venue", False))
    if not orig or not dest:
        return {"status": "skipped", "routing_mode": "skipped", "topology_type": tt, "is_real_venue": real, "summary": None, "steps": [], "distance_m": None, "estimated_walk_minutes": None, "congestion_avoided": False, "avoided_zones": [], "unobserved_zones_on_route": [], "data_origin": "not_computed"}, []
    if orig == dest:
        return {"status": "computed", "routing_mode": "baseline_distance_only" if not report else "crowd_weighted_same_as_baseline", "topology_type": tt, "is_real_venue": real, "summary": f"{orig} (already at destination)", "steps": [f"You are already at {orig}."], "distance_m": 0.0, "estimated_walk_minutes": 0, "congestion_avoided": False, "avoided_zones": [], "unobserved_zones_on_route": [], "data_origin": "distance_only_no_crowd_data" if not report else _route_origin(report, mode, total_zones)}, []
    nz = {n["id"]: n.get("zone") for n in topo.get("nodes", [])}
    adj: dict[str, list[tuple[str, dict[str, Any]]]] = {k: [] for k in nz}
    for e in topo.get("edges", []):
        adj.setdefault(e["from"], []).append((e["to"], e))
        adj.setdefault(e["to"], []).append((e["from"], e))
    bp, bd, bi = _dijkstra(orig, dest, adj, nz, report, False)
    if bp is None:
        return {"status": "unreachable", "routing_mode": "unreachable", "topology_type": tt, "is_real_venue": real, "summary": None, "steps": [], "distance_m": None, "estimated_walk_minutes": None, "congestion_avoided": False, "avoided_zones": [], "unobserved_zones_on_route": [], "data_origin": "not_computed"}, [f"No valid route found between '{orig}' and '{dest}'."]
    wp, wd, wi = _dijkstra(orig, dest, adj, nz, report, True)
    assert wp is not None
    warns: list[str] = []
    bh = sorted({z for i in bi for z in i["high"]})
    wh = sorted({z for i in wi for z in i["high"]})
    unobs = sorted({z for i in wi for z in i["unobserved"]})
    avoided: list[str] = []
    avoid_flag = False
    if not report:
        rmode, cp, cd, ci, do = "baseline_distance_only", bp, bd, bi, "distance_only_no_crowd_data"
        warns.append("Ordinary shortest-path by distance — no crowd/congestion data was available to evaluate detours.")
    else:
        do = _route_origin(report, mode, total_zones)
        if wp != bp and any(z not in wh for z in bh):
            rmode, avoid_flag, avoided, cp, cd, ci = "crowd_weighted_rerouted", True, [z for z in bh if z not in wh], wp, wd, wi
        elif wh:
            rmode, cp, cd, ci = "crowd_weighted_all_congested", wp, wd, wi
            warns.append(f"All valid routes pass through high-density zone(s): {', '.join(wh)}. Consider waiting 5-10 minutes if non-urgent.")
        else:
            rmode, cp, cd, ci = "crowd_weighted_same_as_baseline", wp, wd, wi
        if unobs:
            warns.append(f"Route passes through zone(s) without occupancy data: {', '.join(unobs)}. Unobserved edges were weighted by distance only.")
    ws = float(topo.get("walk_speed_mps", 1.2))
    return {
        "status": "computed", "routing_mode": rmode, "topology_type": tt, "is_real_venue": real,
        "summary": " → ".join(cp),
        "steps": [f"Go from {i['from']} to {i['to']} ({int(round(i['distance_m']))}m)" for i in ci],
        "distance_m": round(cd, 1), "estimated_walk_minutes": max(1, round((cd / ws) / 60.0)),
        "congestion_avoided": avoid_flag, "avoided_zones": avoided, "unobserved_zones_on_route": unobs, "data_origin": do,
    }, warns


def _recommend(crowd: dict[str, Any], route: dict[str, Any], wait: dict[str, Any], ep: str | None, mode: str) -> dict[str, Any]:
    notes = ["Contains illustrative values from explicit simulation mode — not supplied or measured data."] if (mode == "simulation" or crowd.get("is_simulated")) else []
    cws = crowd.get("congestion_warnings", [])
    if cws:
        top = sorted(cws, key=lambda w: w["percentage"], reverse=True)[0]
        sec = f"Suggested detour: {route['summary']} (avoids {', '.join(route['avoided_zones'])})." if (route.get("congestion_avoided") and route.get("summary")) else "Threshold-based congestion indicator only — follow official venue staff guidance for safety decisions."
        return {"primary": f"High congestion threshold reached in {top['zone']} ({top['percentage']:.1f}% of listed capacity). Prefer lower-density corridors or delay movement if non-urgent.", "secondary": sec, "category": "congestion_advisory", "urgency": "high", "notes": notes}
    if crowd["status"] == "unavailable" and wait["status"] in ("unavailable", "skipped"):
        return {"primary": "Insufficient occupancy and queue data to evaluate crowd conditions or wait times.", "secondary": "Provide zone_counts and/or queue_lengths for data-backed results, or explicitly set mode='simulation' with an event_phase for an illustrative scenario.", "category": "data_needed", "urgency": "low", "notes": notes}
    if wait["status"] == "computed" and wait.get("service_point"):
        rk = [r for r in wait.get("ranked_alternatives", []) if r["estimated_minutes"] is not None]
        best, est = wait["service_point"], wait["estimated_minutes"]
        pri = (f"{best} has the shortest estimated wait (~{est} min, {rk[1]['estimated_minutes'] - est} min faster than {rk[1]['service_point']})." if (len(rk) >= 2 and rk[1]["estimated_minutes"] > est) else f"Estimated wait at {best} is ~{est} min ({wait['estimation_method']}).")
        sec = f"Route: {route['summary']} (~{route['estimated_walk_minutes']} min walk)." if (route.get("status") == "computed" and route.get("summary")) else ("Mid-event periods can change quickly before breaks; re-check if your plans shift." if ep == "during" else "Confirm posted wait times on site, as queue estimates do not account for live interruptions.")
        urg = "medium" if crowd["overall"] == "medium" else ("high" if crowd["overall"] == "high" else "low")
        return {"primary": pri, "secondary": sec, "category": "dining" if best.startswith("Food Court") else "timing", "urgency": urg, "notes": notes}
    if route.get("routing_mode") == "baseline_distance_only":
        return {"primary": f"Baseline shortest-distance route: {route['summary']} ({route['distance_m']}m).", "secondary": "No occupancy data was available to evaluate congestion; supply zone_counts to enable crowd-aware rerouting.", "category": "data_needed", "urgency": "low", "notes": notes}
    if crowd["overall"] == "low":
        return {"primary": "Observed zones are currently at low occupancy (<40% of listed capacity).", "secondary": "Good opportunity to move between sections or visit service areas before peak periods.", "category": "exploration", "urgency": "low", "notes": notes}
    return {"primary": f"Observed zones are at {crowd['overall']} occupancy ({crowd['density_percentage']}%).", "secondary": "Provide origin/destination or queue_lengths for route and wait-time details.", "category": "comfort", "urgency": "medium" if crowd["overall"] == "medium" else "high", "notes": notes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage 2: Weighted Dijkstra routing & contextual recommendations.")
    parser.add_argument("--input", type=Path, default=None, help="Stage 1 JSON file (reads stdin when omitted).")
    args = parser.parse_args(argv)
    raw = args.input.read_text(encoding="utf-8") if args.input else sys.stdin.read()
    try:
        stage1 = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(json.dumps({"status": "invalid_input", "errors": [{"code": "INVALID_JSON", "field": "$", "received": raw[:200], "message": f"Invalid Stage 1 JSON: {exc}", "suggestions": []}], "meta": {"schema_version": SCHEMA_VERSION, "execution_path": "python_script", "live_sensor_data": False}}, indent=2))
        return 2
    if stage1.get("status") == "invalid_input":
        print(json.dumps(stage1, indent=2))
        return 2
    topo = stage1.get("topology_override") or json.loads(EMBEDDED_TOPOLOGY_JSON)
    crowd, wait = stage1["crowd_level"], stage1["wait_time"]
    route, rw = _optimize_route(stage1.get("origin"), stage1.get("destination"), topo, crowd["zone_report"], stage1["mode"], int(stage1.get("total_zones", 10)))
    rec = _recommend(crowd, route, wait, stage1.get("event_phase"), stage1["mode"])
    assumptions = ["Food Court Alpha (900) and Food Court Beta (600) split the 1,500 combined 'Food Court Area' from crowd_agent.txt."]
    if topo.get("topology_type") == "synthetic_example":
        assumptions.append("Routing uses an example synthetic stadium topology (not a real venue map) with walk_speed_mps=1.2.")
    if wait.get("estimation_method") == "throughput_formula":
        assumptions.append("Queue formula assumes steady FIFO single-line service at the stated throughput_per_hour with a ±15% heuristic base range.")
    if wait.get("phase_modifier_minutes", 0) > 0:
        assumptions.append(f"Event-phase modifier (+{wait['phase_modifier_minutes']} min) is a documented heuristic assumption added to base estimate and range bounds.")
    if crowd["is_simulated"]:
        assumptions.append(f"Missing zone counts were populated from the illustrative '{stage1.get('event_phase')}' scenario profile because mode='simulation' was explicitly requested.")
    out = {
        "status": "ok",
        "mode": stage1["mode"],
        "is_simulated": bool(crowd["is_simulated"]),
        "query": stage1["query"],
        "intent": stage1["intent"],
        "stages_executed": ["validate", "crowd_density", "queue_estimator", "route_optimizer", "recommendations"],
        "warnings": list(stage1.get("warnings", [])) + rw,
        "response": {"crowd_level": crowd, "route": route, "wait_time": wait, "recommendation": rec},
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "generated_at": stage1.get("generated_at"),
            "execution_path": "python_script",
            "live_sensor_data": False,
            "is_estimate": True,
            "provenance": stage1["provenance"],
            "assumptions": assumptions,
            "limitations": list(DEFAULT_LIMITATIONS),
        },
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
