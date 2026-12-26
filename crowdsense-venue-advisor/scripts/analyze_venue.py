#!/usr/bin/env python3
"""Standalone Stage 1 CLI: Validate input, analyze crowd density & queue wait times.

- Python 3.9+ standard library only; zero sibling imports; runs from any temp dir.
- Emits structured JSON to stdout for piping into `route_and_advise.py`.
- Exit 0 on ok, exit 2 on invalid_input.
"""
from __future__ import annotations

import argparse, difflib, json, math, sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
VALID_MODES = ("supplied_data", "simulation")
VALID_INTENTS = ("navigation", "queue", "crowd", "experience", "all")
VALID_EVENT_PHASES = ("pre-event", "during", "halftime", "post-event")
VALID_SERVICE_TYPES = ("food", "restroom", "merchandise", "gate")
QUEUE_LENGTH_DEFINITION = "number of people waiting ahead of the user"
TREND_DEADBAND_PCT = 2.0
HIGH_ALERT_THRESHOLD = 85.0
TIER_WAIT_MODELS = {"low": (3, (2, 4)), "medium": (7, (5, 8)), "high": (13, (10, 15))}

# Embedded reference data (does not count toward Agensi's 20 KB logic guideline).
EMBEDDED_DATA_JSON = r'''{"zones":{"Section A":{"capacity":5000,"type":"seating"},"Section B":{"capacity":5000,"type":"seating"},"Section C":{"capacity":4500,"type":"seating"},"Section D":{"capacity":4500,"type":"seating"},"Concourse North":{"capacity":2000,"type":"walkway"},"Concourse South":{"capacity":2000,"type":"walkway"},"Food Court Alpha":{"capacity":900,"type":"service","assumption_note":"Split from the 1,500 combined 'Food Court Area' listed in crowd_agent.txt (Alpha=900, Beta=600)."},"Food Court Beta":{"capacity":600,"type":"service","assumption_note":"Split from the 1,500 combined 'Food Court Area' listed in crowd_agent.txt (Alpha=900, Beta=600)."},"Entry Plaza":{"capacity":3000,"type":"ingress_egress"},"VIP Lounge":{"capacity":500,"type":"premium"}},"service_points":{"Food Court Alpha":{"service_type":"food","zone":"Food Court Alpha","node":"Food Court Alpha","capacity_tier":"high","throughput_per_hour":40},"Food Court Beta":{"service_type":"food","zone":"Food Court Beta","node":"Food Court Beta","capacity_tier":"medium","throughput_per_hour":25},"Restroom Block 1":{"service_type":"restroom","zone":"Concourse North","node":"Restroom Block 1","capacity_tier":"medium","throughput_per_hour":null,"assumption_note":"No numeric throughput specified in queue_agent.txt."},"Restroom Block 2":{"service_type":"restroom","zone":"Concourse North","node":"Restroom Block 2","capacity_tier":"medium","throughput_per_hour":null,"assumption_note":"No numeric throughput specified in queue_agent.txt."},"Restroom Block 3":{"service_type":"restroom","zone":"Concourse South","node":"Restroom Block 3","capacity_tier":"medium","throughput_per_hour":null,"assumption_note":"No numeric throughput specified in queue_agent.txt."},"Restroom Block 4":{"service_type":"restroom","zone":"Concourse South","node":"Restroom Block 4","capacity_tier":"medium","throughput_per_hour":null,"assumption_note":"No numeric throughput specified in queue_agent.txt."},"Merchandise Zone":{"service_type":"merchandise","zone":"Entry Plaza","node":"Merchandise Zone","capacity_tier":"low","throughput_per_hour":15},"Main Gate":{"service_type":"gate","zone":"Entry Plaza","node":"Main Gate","capacity_tier":"high","throughput_per_hour":120},"North Gate":{"service_type":"gate","zone":"Entry Plaza","node":"North Gate","capacity_tier":"high","throughput_per_hour":120},"South Gate":{"service_type":"gate","zone":"Entry Plaza","node":"South Gate","capacity_tier":"high","throughput_per_hour":120},"East Gate":{"service_type":"gate","zone":"Entry Plaza","node":"East Gate","capacity_tier":"high","throughput_per_hour":120}},"scenario_profiles":{"description":"Illustrative occupancy ratios used ONLY when mode='simulation' is explicitly requested.","pre-event":{"Section A":0.28,"Section B":0.25,"Section C":0.2,"Section D":0.22,"Concourse North":0.58,"Concourse South":0.48,"Food Court Alpha":0.35,"Food Court Beta":0.28,"Entry Plaza":0.82,"VIP Lounge":0.45},"during":{"Section A":0.88,"Section B":0.8,"Section C":0.74,"Section D":0.72,"Concourse North":0.25,"Concourse South":0.2,"Food Court Alpha":0.28,"Food Court Beta":0.18,"Entry Plaza":0.15,"VIP Lounge":0.55},"halftime":{"Section A":0.55,"Section B":0.5,"Section C":0.48,"Section D":0.46,"Concourse North":0.82,"Concourse South":0.35,"Food Court Alpha":0.88,"Food Court Beta":0.52,"Entry Plaza":0.25,"VIP Lounge":0.65},"post-event":{"Section A":0.32,"Section B":0.3,"Section C":0.28,"Section D":0.25,"Concourse North":0.76,"Concourse South":0.68,"Food Court Alpha":0.2,"Food Court Beta":0.15,"Entry Plaza":0.9,"VIP Lounge":0.3}},"nodes":[{"id":"Main Gate","zone":"Entry Plaza"},{"id":"North Gate","zone":"Entry Plaza"},{"id":"South Gate","zone":"Entry Plaza"},{"id":"East Gate","zone":"Entry Plaza"},{"id":"Merchandise Zone","zone":"Entry Plaza"},{"id":"First Aid Station","zone":"Concourse South"},{"id":"VIP Lounge","zone":"VIP Lounge"},{"id":"Concourse North","zone":"Concourse North"},{"id":"Concourse South","zone":"Concourse South"},{"id":"Section A","zone":"Section A"},{"id":"Section B","zone":"Section B"},{"id":"Section C","zone":"Section C"},{"id":"Section D","zone":"Section D"},{"id":"Food Court Alpha","zone":"Food Court Alpha"},{"id":"Food Court Beta","zone":"Food Court Beta"},{"id":"Restroom Block 1","zone":"Concourse North"},{"id":"Restroom Block 2","zone":"Concourse North"},{"id":"Restroom Block 3","zone":"Concourse South"},{"id":"Restroom Block 4","zone":"Concourse South"}],"topology_type":"synthetic_example","is_real_venue":false}'''


def _utc_now(include: bool) -> str | None:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z") if include else None


def _suggest(val: str, pool: list[str]) -> list[str]:
    return difflib.get_close_matches(val, pool, n=5, cutoff=0.35)


def _err(code: str, field: str, received: Any, msg: str, suggestions: list[str] | None = None) -> dict[str, Any]:
    return {"code": code, "field": field, "received": received, "message": msg, "suggestions": suggestions or []}


def _tier(pct: float) -> str:
    return "low" if pct < 40.0 else ("medium" if pct <= 70.0 else "high")


def _invalid(errors: list[dict[str, Any]], venue: dict[str, Any], mode: str | None = None, query: str | None = None, include_ts: bool = True) -> dict[str, Any]:
    return {
        "status": "invalid_input",
        "mode": mode,
        "query": query,
        "errors": errors,
        "warnings": [],
        "valid_options": {
            "modes": list(VALID_MODES),
            "event_phases": list(VALID_EVENT_PHASES),
            "service_types": list(VALID_SERVICE_TYPES),
            "zones": sorted(venue.get("zones", {}).keys()),
            "nodes": sorted(n["id"] for n in venue.get("nodes", []) if isinstance(n, dict) and "id" in n),
        },
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "generated_at": _utc_now(include_ts),
            "execution_path": "python_script",
            "live_sensor_data": False,
        },
    }


def _validate_graph(graph: Any, known_zones: set[str]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    if not isinstance(graph, dict):
        return None, [_err("INVALID_VENUE_GRAPH", "custom_venue_graph", type(graph).__name__, "Venue graph must be an object.")]
    nodes, edges = graph.get("nodes"), graph.get("edges")
    if not isinstance(nodes, list) or not nodes:
        return None, [_err("INVALID_VENUE_GRAPH", "custom_venue_graph.nodes", nodes, "'nodes' must be a non-empty list.")]
    if not isinstance(edges, list):
        return None, [_err("INVALID_VENUE_GRAPH", "custom_venue_graph.edges", edges, "'edges' must be a list.")]
    errs: list[dict[str, Any]] = []
    nids: set[str] = set()
    for i, n in enumerate(nodes):
        if not isinstance(n, dict) or not isinstance(n.get("id"), str) or not n["id"].strip():
            errs.append(_err("INVALID_VENUE_GRAPH", f"custom_venue_graph.nodes[{i}]", n, "Node requires non-empty string 'id'."))
            continue
        nids.add(n["id"])
        z = n.get("zone")
        if z is not None and z not in known_zones:
            errs.append(_err("UNKNOWN_ZONE", f"custom_venue_graph.nodes[{i}].zone", z, f"Unknown zone '{z}'.", _suggest(str(z), sorted(known_zones))))
    for i, e in enumerate(edges):
        if not isinstance(e, dict):
            errs.append(_err("INVALID_VENUE_GRAPH", f"custom_venue_graph.edges[{i}]", e, "Edge must be an object."))
            continue
        for k in ("from", "to"):
            if e.get(k) not in nids:
                errs.append(_err("UNKNOWN_NODE", f"custom_venue_graph.edges[{i}].{k}", e.get(k), f"Undefined node '{e.get(k)}'.", _suggest(str(e.get(k)), sorted(nids))))
        d = e.get("distance_m")
        if not isinstance(d, (int, float)) or isinstance(d, bool) or d < 0:
            errs.append(_err("INVALID_VALUE", f"custom_venue_graph.edges[{i}].distance_m", d, "'distance_m' must be >= 0."))
        cz = e.get("corridor_zone")
        if cz is not None and cz not in known_zones:
            errs.append(_err("UNKNOWN_ZONE", f"custom_venue_graph.edges[{i}].corridor_zone", cz, f"Unknown corridor_zone '{cz}'.", _suggest(str(cz), sorted(known_zones))))
    ws = graph.get("walk_speed_mps", 1.2)
    if not isinstance(ws, (int, float)) or isinstance(ws, bool) or ws <= 0:
        errs.append(_err("INVALID_VALUE", "custom_venue_graph.walk_speed_mps", ws, "'walk_speed_mps' must be > 0."))
    if errs:
        return None, errs
    return {
        "topology_type": graph.get("topology_type", "user_supplied"),
        "is_real_venue": bool(graph.get("is_real_venue", True)),
        "label": graph.get("label", "User-supplied venue topology"),
        "walk_speed_mps": float(ws),
        "nodes": nodes,
        "edges": edges,
    }, []


def _infer_intent(p: dict[str, Any]) -> str:
    if p.get("intent") in VALID_INTENTS:
        return p["intent"]
    q = str(p.get("query", "")).lower()
    has_r, has_s = bool(p.get("origin") and p.get("destination")), bool(p.get("service_type") or p.get("queue_lengths"))
    if has_r and not has_s:
        return "navigation"
    if has_s and not has_r:
        return "queue"
    if any(k in q for k in ("route", "path", "navigate", "walk", "way to", "directions")):
        return "navigation" if not has_s else "all"
    if any(k in q for k in ("wait", "queue", "line", "food", "restroom", "merch")):
        return "queue"
    if any(k in q for k in ("crowd", "density", "busy", "packed", "congest")):
        return "crowd"
    if any(k in q for k in ("recommend", "suggest", "tip", "best option")):
        return "experience"
    return "all"


def _validate_counts(m: Any, fk: str, zset: set[str], zones: list[str], errs: list[dict[str, Any]]) -> None:
    if m is None:
        return
    if not isinstance(m, dict):
        errs.append(_err("INVALID_VALUE", fk, m, f"'{fk}' must be an object."))
        return
    for zn, c in m.items():
        if zn not in zset:
            errs.append(_err("UNKNOWN_ZONE", f"{fk}.{zn}", zn, f"Unknown zone '{zn}'.", _suggest(str(zn), zones)))
        elif not isinstance(c, int) or isinstance(c, bool) or c < 0:
            errs.append(_err("INVALID_VALUE", f"{fk}.{zn}", c, f"Count for '{zn}' must be a non-negative integer."))


def _validate_sp_map(m: Any, fk: str, sps: dict[str, Any], sp_names: list[str], errs: list[dict[str, Any]], int_only: bool, code: str) -> None:
    if m is None:
        return
    if not isinstance(m, dict):
        errs.append(_err("INVALID_VALUE", fk, m, f"'{fk}' must be an object."))
        return
    for sp, v in m.items():
        if sp not in sps:
            errs.append(_err("UNKNOWN_NODE", f"{fk}.{sp}", sp, f"Unknown service point '{sp}'.", _suggest(str(sp), sp_names)))
        elif int_only and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
            errs.append(_err(code, f"{fk}.{sp}", v, f"Queue length for '{sp}' must be a non-negative integer."))
        elif not int_only and (not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0):
            errs.append(_err(code, f"{fk}.{sp}", v, f"Throughput for '{sp}' must be > 0."))


def _validate_request(p: Any, venue: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any]]:
    eff = dict(venue)
    if not isinstance(p, dict):
        return None, [_err("INVALID_JSON", "$", type(p).__name__, "Payload must be a JSON object.")], eff
    errs: list[dict[str, Any]] = []
    q = p.get("query")
    if not isinstance(q, str) or not q.strip():
        errs.append(_err("MISSING_REQUIRED_FIELD", "query", q, "'query' must be non-empty."))
    mode = p.get("mode", "supplied_data")
    if mode not in VALID_MODES:
        errs.append(_err("INVALID_MODE", "mode", mode, "Invalid mode.", list(VALID_MODES)))
    for fk, allowed in (("intent", VALID_INTENTS), ("event_phase", VALID_EVENT_PHASES), ("service_type", VALID_SERVICE_TYPES)):
        v = p.get(fk)
        if v is not None and v not in allowed:
            errs.append(_err("INVALID_VALUE", fk, v, f"Invalid {fk}.", list(allowed)))
    ep, st = p.get("event_phase"), p.get("service_type")
    if mode == "simulation" and not ep:
        errs.append(_err("MISSING_REQUIRED_FIELD", "event_phase", ep, "Required for simulation mode.", list(VALID_EVENT_PHASES)))

    zones = sorted(venue.get("zones", {}).keys())
    if p.get("custom_venue_graph") is not None:
        ng, gerr = _validate_graph(p["custom_venue_graph"], set(zones))
        errs.extend(gerr)
        if ng is not None:
            eff.update(ng)

    nodes = sorted(n["id"] for n in eff.get("nodes", []))
    for fk in ("origin", "destination"):
        v = p.get(fk)
        if v is not None and (not isinstance(v, str) or v not in nodes):
            errs.append(_err("UNKNOWN_NODE", fk, v, f"Unknown {fk} node '{v}'.", _suggest(str(v), nodes)))

    _validate_counts(p.get("zone_counts"), "zone_counts", set(zones), zones, errs)
    _validate_counts(p.get("previous_zone_counts"), "previous_zone_counts", set(zones), zones, errs)
    sps = eff.get("service_points", {})
    sp_names = sorted(sps.keys())
    ql, to = p.get("queue_lengths"), p.get("throughput_overrides")
    _validate_sp_map(ql, "queue_lengths", sps, sp_names, errs, True, "INVALID_VALUE")
    _validate_sp_map(to, "throughput_overrides", sps, sp_names, errs, False, "INVALID_THROUGHPUT")
    for sp, meta in sps.items():
        r = meta.get("throughput_per_hour")
        if r is not None and (not isinstance(r, (int, float)) or isinstance(r, bool) or r <= 0):
            errs.append(_err("INVALID_THROUGHPUT", f"service_points.{sp}.throughput_per_hour", r, f"Configured throughput for '{sp}' must be > 0."))

    if errs:
        return None, errs, eff
    return {
        "query": q.strip(), "mode": mode, "intent": _infer_intent(p),
        "origin": p.get("origin"), "destination": p.get("destination"),
        "service_type": st, "event_phase": ep,
        "zone_counts": dict(p.get("zone_counts") or {}),
        "previous_zone_counts": dict(p.get("previous_zone_counts") or {}),
        "queue_lengths": dict(ql or {}),
        "throughput_overrides": dict(to or {}),
        "has_custom_graph": p.get("custom_venue_graph") is not None,
    }, [], eff


def _analyze_crowd(zones: dict[str, Any], counts: dict[str, int], prev: dict[str, int], mode: str, ep: str | None, profiles: dict[str, Any]) -> tuple[dict[str, Any], list[str], str]:
    warns: list[str] = []
    report: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    cwarns: list[dict[str, Any]] = []
    prof = profiles.get(ep, {}) if (mode == "simulation" and ep) else {}
    sup = sim = csum = capsum = 0
    for zn, zm in zones.items():
        cap = int(zm["capacity"])
        if zn in counts:
            cnt, orig = int(counts[zn]), "user_supplied"
            sup += 1
        elif mode == "simulation" and zn in prof:
            cnt, orig = int(round(cap * float(prof[zn]))), "simulated_scenario_profile"
            sim += 1
        else:
            missing.append(zn)
            continue
        pct = round((cnt / cap) * 100.0, 1)  # Never clamp above 100%
        over = pct > 100.0
        trend = "unknown"
        if orig == "user_supplied" and zn in prev:
            delta = pct - round((prev[zn] / cap) * 100.0, 1)
            trend = "increasing" if delta > TREND_DEADBAND_PCT else ("decreasing" if delta < -TREND_DEADBAND_PCT else "stable")
        report[zn] = {"count": cnt, "capacity": cap, "percentage": pct, "over_capacity": over, "level": _tier(pct), "trend": trend, "data_origin": orig}
        csum += cnt; capsum += cap
        if over or pct > HIGH_ALERT_THRESHOLD:
            kind = "over_capacity" if over else "high_density"
            lim = ">100%" if over else ">85%"
            cwarns.append({"zone": zn, "percentage": pct, "type": kind, "message": f"{zn} is at {pct:.1f}% of listed capacity ({lim}). Threshold-based congestion indicator only — not a safety assessment."})
    obs, tot = len(report), len(zones)
    cov = round(obs / tot, 2) if tot else 0.0
    if obs == 0:
        warns.append("No zone occupancy data was supplied (and simulation mode was not requested). Crowd density could not be calculated.")
        return {"status": "unavailable", "overall": "unknown", "density_percentage": None, "coverage_ratio": cov, "is_simulated": False, "zone_report": report, "missing_zones": missing, "congestion_warnings": cwarns}, warns, "missing"
    opct = round((csum / capsum) * 100.0, 1)
    if missing:
        warns.append(f"Partial occupancy coverage ({obs}/{tot} zones). Overall density reflects observed zones only. Missing: {', '.join(missing)}.")
    if sup and sim:
        prov = "mixed_user_and_simulated"
        warns.append("Simulation mode filled missing zones from illustrative scenario profile (not measured data).")
    elif sim:
        prov = "simulated_scenario_profile"
        warns.append(f"All occupancy values were generated from the illustrative '{ep}' scenario profile (not measured data).")
    else:
        prov = "partial_user_supplied" if missing else "user_supplied"
    return {"status": "partial" if missing else "computed", "overall": _tier(opct), "density_percentage": opct, "coverage_ratio": cov, "is_simulated": sim > 0, "zone_report": report, "missing_zones": missing, "congestion_warnings": cwarns}, warns, prov


def _estimate_queues(sps: dict[str, Any], report: dict[str, Any], st: str | None, ql: dict[str, int], to: dict[str, float], ep: str | None, dest: str | None) -> tuple[dict[str, Any], list[str], str]:
    warns: list[str] = []
    if st is None and dest in sps:
        st = sps[dest]["service_type"]
    cands = sorted(k for k, v in sps.items() if v["service_type"] == st) if st else sorted(ql.keys())
    if not cands:
        return {"status": "skipped", "service_point": None, "queue_length_definition": QUEUE_LENGTH_DEFINITION, "queue_length_ahead": None, "throughput_per_hour": None, "estimation_method": "skipped", "base_estimated_minutes": None, "phase_modifier_minutes": 0, "estimated_minutes": None, "range_minutes": None, "range_note": None, "crowd_level": "unknown", "data_origin": "not_computed", "ranked_alternatives": []}, warns, ("user_supplied" if ql else "missing")
    ev = []
    for sp in cands:
        m = sps[sp]
        stype, ze = m["service_type"], report.get(m["zone"])
        cl = ze["level"] if ze else "unknown"
        tp = to.get(sp, m.get("throughput_per_hour"))
        mod = 3 if (ep == "halftime" and stype == "food") else (5 if (ep == "post-event" and stype == "gate") else 0)
        tp_f = float(tp) if tp is not None else None
        if sp in ql:
            if tp is not None and tp > 0:
                bm = (int(ql[sp]) / float(tp)) * 60.0
                ev.append({"status": "computed", "service_point": sp, "queue_length_ahead": int(ql[sp]), "throughput_per_hour": tp_f, "estimation_method": "throughput_formula", "base_estimated_minutes": round(bm, 1), "phase_modifier_minutes": mod, "estimated_minutes": round(bm) + mod, "range_minutes": [max(0, math.floor(bm * 0.85)) + mod, math.ceil(bm * 1.15) + mod], "range_note": "±15% heuristic on base, then phase modifier added to estimate and bounds.", "crowd_level": cl, "data_origin": "user_supplied"})
                continue
            warns.append(f"Queue length provided for '{sp}', but throughput is unavailable.")
        if ze is not None:
            be, (tl, th) = TIER_WAIT_MODELS[cl]
            do = "simulated_scenario_profile" if ze["data_origin"] == "simulated_scenario_profile" else "derived_from_user_occupancy"
            ev.append({"status": "computed", "service_point": sp, "queue_length_ahead": ql.get(sp), "throughput_per_hour": tp_f, "estimation_method": "density_tier_rough_estimate", "base_estimated_minutes": float(be), "phase_modifier_minutes": mod, "estimated_minutes": be + mod, "range_minutes": [tl + mod, th + mod], "range_note": "Rough density-tier heuristic with phase modifier added to estimate and bounds.", "crowd_level": cl, "data_origin": do})
        else:
            warns.append(f"Wait-time unavailable for '{sp}': no valid throughput or zone occupancy.")
            ev.append({"status": "unavailable", "service_point": sp, "queue_length_ahead": ql.get(sp), "throughput_per_hour": tp_f, "estimation_method": "unavailable", "base_estimated_minutes": None, "phase_modifier_minutes": mod, "estimated_minutes": None, "range_minutes": None, "range_note": None, "crowd_level": "unknown", "data_origin": "unavailable"})
    ev.sort(key=lambda i: (0 if i["status"] == "computed" else 1, i["estimated_minutes"] if i["estimated_minutes"] is not None else 999999, i["service_point"]))
    res = dict(ev[0])
    res["queue_length_definition"] = QUEUE_LENGTH_DEFINITION
    res["ranked_alternatives"] = [{k: i[k] for k in ("service_point", "estimation_method", "base_estimated_minutes", "phase_modifier_minutes", "estimated_minutes", "range_minutes", "data_origin")} for i in ev]
    qprov = ("user_supplied" if all(c in ql for c in cands) else "partial_user_supplied") if ql else "missing"
    return res, warns, qprov


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage 1: Validate input, analyze crowd density & queue wait times.")
    parser.add_argument("--input", type=Path, default=None, help="Input JSON file (reads stdin when omitted).")
    parser.add_argument("--venue", type=Path, default=None, help="Optional custom venue-model JSON file.")
    parser.add_argument("--no-timestamp", action="store_true", help="Emit null meta.generated_at for deterministic diffs.")
    args = parser.parse_args(argv)
    venue = json.loads(args.venue.read_text(encoding="utf-8")) if args.venue else json.loads(EMBEDDED_DATA_JSON)
    raw = args.input.read_text(encoding="utf-8") if args.input else sys.stdin.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(json.dumps(_invalid([_err("INVALID_JSON", "$", raw[:200], f"Failed to parse JSON input: {exc}")], venue, include_ts=not args.no_timestamp), indent=2))
        return 2
    norm, errs, eff = _validate_request(payload, venue)
    if errs or norm is None:
        print(json.dumps(_invalid(errs, eff, payload.get("mode") if isinstance(payload, dict) else None, payload.get("query") if isinstance(payload, dict) else None, not args.no_timestamp), indent=2))
        return 2
    crowd, cw, cprov = _analyze_crowd(eff.get("zones", {}), norm["zone_counts"], norm["previous_zone_counts"], norm["mode"], norm["event_phase"], eff.get("scenario_profiles", {}))
    wait, qw, qprov = _estimate_queues(eff.get("service_points", {}), crowd["zone_report"], norm["service_type"], norm["queue_lengths"], norm["throughput_overrides"], norm["event_phase"], norm["destination"])
    out = {
        "stage": "analyzed",
        "status": "ok",
        "mode": norm["mode"],
        "is_simulated": bool(crowd["is_simulated"]),
        "query": norm["query"],
        "intent": norm["intent"],
        "origin": norm["origin"],
        "destination": norm["destination"],
        "event_phase": norm["event_phase"],
        "warnings": cw + qw,
        "crowd_level": crowd,
        "wait_time": wait,
        "total_zones": len(eff.get("zones", {})),
        "topology_override": (
            {k: eff[k] for k in ("topology_type", "is_real_venue", "walk_speed_mps", "nodes", "edges")}
            if (norm["has_custom_graph"] or args.venue is not None)
            else None
        ),
        "provenance": {"zone_counts": cprov, "queue_lengths": qprov, "venue_topology": eff.get("topology_type", "synthetic_example")},
        "generated_at": _utc_now(not args.no_timestamp),
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
