"""Validation, constants, and response builders for CrowdSense Venue Advisor."""

from __future__ import annotations

import difflib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
VALID_MODES = ("supplied_data", "simulation")
VALID_INTENTS = ("navigation", "queue", "crowd", "experience", "all")
VALID_EVENT_PHASES = ("pre-event", "during", "halftime", "post-event")
VALID_SERVICE_TYPES = ("food", "restroom", "merchandise", "gate")

DEFAULT_VENUE_PATH = Path(__file__).resolve().parent.parent / "references" / "venue-model.json"

QUEUE_LENGTH_DEFINITION = "number of people waiting ahead of the user"

DEFAULT_LIMITATIONS = [
    "No live sensor, camera, GPS, Wi-Fi, or ticketing feed is connected; all outputs are estimates.",
    "Queue estimates assume steady FIFO service and do not model bursty arrivals, service interruptions, group orders, or live throughput changes.",
    "Phase modifiers (+3 min halftime food, +5 min post-event gate) and the ±15% range are heuristic assumptions, not measured statistical accuracy.",
    "Congestion warnings are occupancy-threshold indicators only and are not structural, fire, or crowd-safety assessments.",
]


def utc_now_iso(include_timestamp: bool = True) -> str | None:
    if not include_timestamp:
        return None
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_venue_model(venue_path: Path | None = None) -> dict[str, Any]:
    path = venue_path or DEFAULT_VENUE_PATH
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def suggest_matches(value: str, candidates: list[str], limit: int = 5) -> list[str]:
    return difflib.get_close_matches(value, candidates, n=limit, cutoff=0.35)


def make_error(
    code: str,
    field: str,
    received: Any,
    message: str,
    suggestions: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "field": field,
        "received": received,
        "message": message,
        "suggestions": suggestions or [],
    }


def build_invalid_input_response(
    errors: list[dict[str, Any]],
    venue_model: dict[str, Any],
    mode: str | None = None,
    query: str | None = None,
    warnings: list[str] | None = None,
    include_timestamp: bool = True,
) -> dict[str, Any]:
    zones = sorted(venue_model.get("zones", {}).keys())
    nodes = sorted(node["id"] for node in venue_model.get("nodes", []) if isinstance(node, dict) and "id" in node)
    return {
        "status": "invalid_input",
        "mode": mode,
        "query": query,
        "errors": errors,
        "warnings": warnings or [],
        "valid_options": {
            "modes": list(VALID_MODES),
            "event_phases": list(VALID_EVENT_PHASES),
            "service_types": list(VALID_SERVICE_TYPES),
            "zones": zones,
            "nodes": nodes,
        },
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "generated_at": utc_now_iso(include_timestamp),
            "execution_path": "python_script",
            "live_sensor_data": False,
        },
    }


def validate_venue_graph(
    graph: Any,
    known_zones: set[str],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(graph, dict):
        return None, [
            make_error(
                "INVALID_VENUE_GRAPH",
                "custom_venue_graph",
                type(graph).__name__,
                "Venue graph must be a JSON object with 'nodes' and 'edges'.",
            )
        ]

    nodes = graph.get("nodes")
    edges = graph.get("edges")
    if not isinstance(nodes, list) or not nodes:
        errors.append(
            make_error(
                "INVALID_VENUE_GRAPH",
                "custom_venue_graph.nodes",
                nodes,
                "Venue graph 'nodes' must be a non-empty list.",
            )
        )
        return None, errors
    if not isinstance(edges, list):
        errors.append(
            make_error(
                "INVALID_VENUE_GRAPH",
                "custom_venue_graph.edges",
                edges,
                "Venue graph 'edges' must be a list.",
            )
        )
        return None, errors

    node_ids: set[str] = set()
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not node["id"].strip():
            errors.append(
                make_error(
                    "INVALID_VENUE_GRAPH",
                    f"custom_venue_graph.nodes[{idx}]",
                    node,
                    "Each node must be an object with a non-empty string 'id'.",
                )
            )
            continue
        node_ids.add(node["id"])
        zone = node.get("zone")
        if zone is not None and zone not in known_zones:
            errors.append(
                make_error(
                    "UNKNOWN_ZONE",
                    f"custom_venue_graph.nodes[{idx}].zone",
                    zone,
                    f"Node zone '{zone}' is not defined in venue zones.",
                    suggest_matches(str(zone), sorted(known_zones)),
                )
            )

    for idx, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(
                make_error(
                    "INVALID_VENUE_GRAPH",
                    f"custom_venue_graph.edges[{idx}]",
                    edge,
                    "Each edge must be a JSON object.",
                )
            )
            continue
        src = edge.get("from")
        dst = edge.get("to")
        dist = edge.get("distance_m")
        if src not in node_ids:
            errors.append(
                make_error(
                    "UNKNOWN_NODE",
                    f"custom_venue_graph.edges[{idx}].from",
                    src,
                    f"Edge source node '{src}' is not defined in 'nodes'.",
                    suggest_matches(str(src), sorted(node_ids)),
                )
            )
        if dst not in node_ids:
            errors.append(
                make_error(
                    "UNKNOWN_NODE",
                    f"custom_venue_graph.edges[{idx}].to",
                    dst,
                    f"Edge target node '{dst}' is not defined in 'nodes'.",
                    suggest_matches(str(dst), sorted(node_ids)),
                )
            )
        if not isinstance(dist, (int, float)) or isinstance(dist, bool) or dist < 0:
            errors.append(
                make_error(
                    "INVALID_VALUE",
                    f"custom_venue_graph.edges[{idx}].distance_m",
                    dist,
                    "Edge 'distance_m' must be a non-negative number.",
                )
            )
        corridor_zone = edge.get("corridor_zone")
        if corridor_zone is not None and corridor_zone not in known_zones:
            errors.append(
                make_error(
                    "UNKNOWN_ZONE",
                    f"custom_venue_graph.edges[{idx}].corridor_zone",
                    corridor_zone,
                    f"Edge corridor_zone '{corridor_zone}' is not defined in venue zones.",
                    suggest_matches(str(corridor_zone), sorted(known_zones)),
                )
            )

    walk_speed = graph.get("walk_speed_mps", 1.2)
    if not isinstance(walk_speed, (int, float)) or isinstance(walk_speed, bool) or walk_speed <= 0:
        errors.append(
            make_error(
                "INVALID_VALUE",
                "custom_venue_graph.walk_speed_mps",
                walk_speed,
                "'walk_speed_mps' must be a positive number.",
            )
        )

    if errors:
        return None, errors

    normalized = {
        "topology_type": graph.get("topology_type", "user_supplied"),
        "is_real_venue": bool(graph.get("is_real_venue", True)),
        "label": graph.get("label", "User-supplied venue topology"),
        "walk_speed_mps": float(walk_speed),
        "nodes": nodes,
        "edges": edges,
    }
    return normalized, []


def infer_intent(payload: dict[str, Any]) -> str:
    explicit = payload.get("intent")
    if explicit in VALID_INTENTS:
        return explicit

    query = str(payload.get("query", "")).lower()
    has_route = bool(payload.get("origin") and payload.get("destination"))
    has_service = bool(payload.get("service_type") or payload.get("queue_lengths"))

    if has_route and not has_service:
        return "navigation"
    if has_service and not has_route:
        return "queue"
    if any(k in query for k in ("route", "path", "navigate", "walk", "way to", "directions")):
        return "navigation" if not has_service else "all"
    if any(k in query for k in ("wait", "queue", "line", "food", "restroom", "merch")):
        return "queue"
    if any(k in query for k in ("crowd", "density", "busy", "packed", "congest")):
        return "crowd"
    if any(k in query for k in ("recommend", "suggest", "tip", "best option")):
        return "experience"
    return "all"


def validate_request(
    payload: Any,
    venue_model: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any]]:
    """Validate incoming request JSON. Returns (normalized_request, errors, effective_venue)."""
    effective_venue = dict(venue_model)
    errors: list[dict[str, Any]] = []

    if not isinstance(payload, dict):
        return None, [
            make_error(
                "INVALID_JSON",
                "$",
                type(payload).__name__,
                "Request payload must be a JSON object.",
            )
        ], effective_venue

    # Query
    query = payload.get("query")
    if not isinstance(query, str) or not query.strip():
        errors.append(
            make_error(
                "MISSING_REQUIRED_FIELD",
                "query",
                query,
                "'query' must be a non-empty string.",
            )
        )

    # Mode
    mode = payload.get("mode", "supplied_data")
    if mode not in VALID_MODES:
        errors.append(
            make_error(
                "INVALID_MODE",
                "mode",
                mode,
                f"Invalid mode '{mode}'. Use 'supplied_data' or 'simulation'.",
                list(VALID_MODES),
            )
        )

    # Intent
    intent_raw = payload.get("intent")
    if intent_raw is not None and intent_raw not in VALID_INTENTS:
        errors.append(
            make_error(
                "INVALID_VALUE",
                "intent",
                intent_raw,
                f"Invalid intent '{intent_raw}'.",
                list(VALID_INTENTS),
            )
        )

    # Event phase
    event_phase = payload.get("event_phase")
    if event_phase is not None and event_phase not in VALID_EVENT_PHASES:
        errors.append(
            make_error(
                "INVALID_VALUE",
                "event_phase",
                event_phase,
                f"Invalid event_phase '{event_phase}'.",
                list(VALID_EVENT_PHASES),
            )
        )
    if mode == "simulation" and not event_phase:
        errors.append(
            make_error(
                "MISSING_REQUIRED_FIELD",
                "event_phase",
                event_phase,
                "'event_phase' is required when mode='simulation'.",
                list(VALID_EVENT_PHASES),
            )
        )

    # Service type
    service_type = payload.get("service_type")
    if service_type is not None and service_type not in VALID_SERVICE_TYPES:
        errors.append(
            make_error(
                "INVALID_VALUE",
                "service_type",
                service_type,
                f"Invalid service_type '{service_type}'.",
                list(VALID_SERVICE_TYPES),
            )
        )

    # Zones
    zones = venue_model.get("zones", {})
    zone_names = sorted(zones.keys())
    zone_set = set(zone_names)

    # Optional custom_venue_graph
    custom_graph = payload.get("custom_venue_graph")
    if custom_graph is not None:
        normalized_graph, graph_errors = validate_venue_graph(custom_graph, zone_set)
        errors.extend(graph_errors)
        if normalized_graph is not None:
            effective_venue.update(normalized_graph)

    # Nodes for origin/destination
    node_names = sorted(n["id"] for n in effective_venue.get("nodes", []))
    node_set = set(node_names)

    origin = payload.get("origin")
    destination = payload.get("destination")
    if origin is not None and (not isinstance(origin, str) or origin not in node_set):
        errors.append(
            make_error(
                "UNKNOWN_NODE",
                "origin",
                origin,
                f"Unknown origin node '{origin}'.",
                suggest_matches(str(origin), node_names),
            )
        )
    if destination is not None and (not isinstance(destination, str) or destination not in node_set):
        errors.append(
            make_error(
                "UNKNOWN_NODE",
                "destination",
                destination,
                f"Unknown destination node '{destination}'.",
                suggest_matches(str(destination), node_names),
            )
        )

    # Zone counts
    zone_counts = payload.get("zone_counts")
    if zone_counts is not None:
        if not isinstance(zone_counts, dict):
            errors.append(
                make_error(
                    "INVALID_VALUE",
                    "zone_counts",
                    zone_counts,
                    "'zone_counts' must be a JSON object mapping zone names to non-negative integers.",
                )
            )
        else:
            for zname, count in zone_counts.items():
                if zname not in zone_set:
                    errors.append(
                        make_error(
                            "UNKNOWN_ZONE",
                            f"zone_counts.{zname}",
                            zname,
                            f"Unknown zone '{zname}'.",
                            suggest_matches(str(zname), zone_names),
                        )
                    )
                elif not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    errors.append(
                        make_error(
                            "INVALID_VALUE",
                            f"zone_counts.{zname}",
                            count,
                            f"Count for zone '{zname}' must be a non-negative integer.",
                        )
                    )

    # Previous zone counts
    prev_counts = payload.get("previous_zone_counts")
    if prev_counts is not None:
        if not isinstance(prev_counts, dict):
            errors.append(
                make_error(
                    "INVALID_VALUE",
                    "previous_zone_counts",
                    prev_counts,
                    "'previous_zone_counts' must be a JSON object mapping zone names to non-negative integers.",
                )
            )
        else:
            for zname, count in prev_counts.items():
                if zname not in zone_set:
                    errors.append(
                        make_error(
                            "UNKNOWN_ZONE",
                            f"previous_zone_counts.{zname}",
                            zname,
                            f"Unknown zone '{zname}'.",
                            suggest_matches(str(zname), zone_names),
                        )
                    )
                elif not isinstance(count, int) or isinstance(count, bool) or count < 0:
                    errors.append(
                        make_error(
                            "INVALID_VALUE",
                            f"previous_zone_counts.{zname}",
                            count,
                            f"Previous count for zone '{zname}' must be a non-negative integer.",
                        )
                    )

    # Queue lengths
    service_points = effective_venue.get("service_points", {})
    sp_names = sorted(service_points.keys())
    queue_lengths = payload.get("queue_lengths")
    if queue_lengths is not None:
        if not isinstance(queue_lengths, dict):
            errors.append(
                make_error(
                    "INVALID_VALUE",
                    "queue_lengths",
                    queue_lengths,
                    "'queue_lengths' must be a JSON object mapping service points to non-negative integers.",
                )
            )
        else:
            for sp_name, qlen in queue_lengths.items():
                if sp_name not in service_points:
                    errors.append(
                        make_error(
                            "UNKNOWN_NODE",
                            f"queue_lengths.{sp_name}",
                            sp_name,
                            f"Unknown service point '{sp_name}'.",
                            suggest_matches(str(sp_name), sp_names),
                        )
                    )
                elif not isinstance(qlen, int) or isinstance(qlen, bool) or qlen < 0:
                    errors.append(
                        make_error(
                            "INVALID_VALUE",
                            f"queue_lengths.{sp_name}",
                            qlen,
                            f"Queue length for '{sp_name}' must be a non-negative integer (people waiting ahead).",
                        )
                    )

    # Optional throughput overrides (allows explicitly testing zero/custom throughput)
    throughput_overrides = payload.get("throughput_overrides")
    if throughput_overrides is not None:
        if not isinstance(throughput_overrides, dict):
            errors.append(
                make_error(
                    "INVALID_VALUE",
                    "throughput_overrides",
                    throughput_overrides,
                    "'throughput_overrides' must be a JSON object mapping service points to positive numbers.",
                )
            )
        else:
            for sp_name, rate in throughput_overrides.items():
                if sp_name not in service_points:
                    errors.append(
                        make_error(
                            "UNKNOWN_NODE",
                            f"throughput_overrides.{sp_name}",
                            sp_name,
                            f"Unknown service point '{sp_name}'.",
                            suggest_matches(str(sp_name), sp_names),
                        )
                    )
                elif not isinstance(rate, (int, float)) or isinstance(rate, bool) or rate <= 0:
                    errors.append(
                        make_error(
                            "INVALID_THROUGHPUT",
                            f"throughput_overrides.{sp_name}",
                            rate,
                            f"Throughput for '{sp_name}' must be a positive number (people per hour).",
                        )
                    )

    if errors:
        return None, errors, effective_venue

    # Also validate built-in service point throughput values if explicitly <= 0
    for sp_name, sp_meta in service_points.items():
        rate = sp_meta.get("throughput_per_hour")
        if rate is not None and (not isinstance(rate, (int, float)) or isinstance(rate, bool) or rate <= 0):
            errors.append(
                make_error(
                    "INVALID_THROUGHPUT",
                    f"service_points.{sp_name}.throughput_per_hour",
                    rate,
                    f"Configured throughput for '{sp_name}' must be > 0.",
                )
            )
    if errors:
        return None, errors, effective_venue

    normalized = {
        "query": query.strip(),
        "mode": mode,
        "intent": infer_intent(payload),
        "origin": origin,
        "destination": destination,
        "service_type": service_type,
        "event_phase": event_phase,
        "event_type": payload.get("event_type"),
        "preferences": payload.get("preferences") or [],
        "zone_counts": dict(zone_counts or {}),
        "previous_zone_counts": dict(prev_counts or {}),
        "queue_lengths": dict(queue_lengths or {}),
        "throughput_overrides": dict(throughput_overrides or {}),
    }
    return normalized, [], effective_venue
