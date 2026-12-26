---
name: crowdsense-venue-advisor
description: Analyzes venue crowd occupancy, estimates queue wait times, optimizes congestion-aware routes, and produces structured JSON recommendations with explicit data provenance. Use when the user asks about stadium or venue crowding, wait times, food/restroom queues, or avoiding congested corridors.
license: MIT
compatibility: Optional Python 3.9+ (standard library only) for deterministic script execution. Each script is self-contained and runs from a temporary file with no sibling imports or package file reads. Core instructions also work without script execution via manual fallback. No network, database, or live sensor access required.
metadata:
  author: CrowdSense AI
  version: "1.2.0"
---

# CrowdSense Venue Advisor

A standalone, transparent **Venue Crowd, Queue & Route Advisor** that consolidates five logical stages into one coherent workflow:

1. **Validate & normalize** user input and operating mode.
2. **Analyze crowd density** strictly from supplied occupancy data (or explicit simulation profiles when opted in).
3. **Optimize routes** using weighted Dijkstra pathfinding on either the embedded example synthetic stadium topology or a user-supplied custom venue graph.
4. **Estimate queue wait times** from `queue_length` (people waiting ahead of the user) and service throughput, or rough density-tier heuristics when queue length is absent.
5. **Generate contextual recommendations** grounded solely in the computed or explicitly simulated results.

> **Honesty & Safety Boundary:** This skill has **no live sensor, camera, GPS, Wi-Fi, or ticketing access**. Never present outputs as live or measured real-time conditions. Occupancy-threshold warnings (`>85%` or `>100%`) are **congestion indicators only** — never claim a zone is structurally, fire-, or crowd-safety unsafe based solely on a percentage threshold.

---

## Operating Modes (Required Distinction)

| Mode | Default? | Missing `zone_counts` behavior |
|---|---|---|
| `supplied_data` | **Yes** | Never silently fill missing zones. Calculate only supplied zones and list all missing zones in `missing_zones`. |
| `simulation` | No (explicit opt-in) | Requires `event_phase` (`pre-event`, `during`, `halftime`, `post-event`). Populates missing zones from the embedded `scenario_profiles`. Tags every generated value `data_origin: "simulated_scenario_profile"` and sets `is_simulated: true`. |

Never enter `simulation` mode unless the user explicitly requests a scenario/simulation.

---

## Input Format

Map the user's request into a JSON object matching:

```json
{
  "query": "string (required)",
  "mode": "supplied_data | simulation (optional, default: supplied_data)",
  "intent": "navigation | queue | crowd | experience | all (optional)",
  "origin": "string | null",
  "destination": "string | null",
  "service_type": "food | restroom | merchandise | gate | null",
  "event_phase": "pre-event | during | halftime | post-event | null (required if mode=simulation)",
  "zone_counts": { "<zone_name>": 1234 },
  "previous_zone_counts": { "<zone_name>": 1100 },
  "queue_lengths": { "<service_point>": 10 },
  "throughput_overrides": { "<service_point>": 25 },
  "custom_venue_graph": "object | null"
}
```

- `queue_length` always means the **number of people waiting ahead of the user**.
- Refer to `references/venue-model.json` for valid default zone names, service points, and example synthetic nodes.
- Refer to `references/output-schema.json` for both `ok` and `invalid_input` response schemas.

---

## Execution Paths

### Option A: Standalone Temporary-File Scripts (Preferred When Host Allows Execution)

> Do not assume the host platform automatically executes bundled scripts. Run this only when your environment supports executing Python 3.9+ scripts.

All three shipped scripts under `scripts/` are **100% self-contained** and deterministically generated from `src/` via `tools/build.py`: standard library only, **zero sibling module imports**, **embedded data**, and **comfortably under Agensi's 20 KB logic guideline per script**:

1. `scripts/validate_input.py` — Stage 1: validates input JSON and emits normalized payload (or `invalid_input` with exit code `2`).
2. `scripts/analyze_crowd_queue.py` — Stage 2: computes crowd density and queue wait times (passes `invalid_input` straight through).
3. `scripts/route_and_advise.py` — Stage 3: runs weighted Dijkstra routing, generates contextual recommendations, and outputs the final schema-compliant JSON (passes `invalid_input` straight through).

```bash
# Write each script unchanged to a temp path, chain via JSON stdin/stdout, then remove temp files.
python3 /tmp/validate_input.py --input request.json | python3 /tmp/analyze_crowd_queue.py | python3 /tmp/route_and_advise.py
```

Optional flags on `validate_input.py`:
- `--venue path/to/custom-venue.json` — override the embedded example synthetic topology with a user-supplied venue graph (or pass `custom_venue_graph` directly inside the JSON input).
- `--no-timestamp` — set `meta.generated_at` to `null` for reproducible diffs/tests.

Exit code `0` indicates `status: "ok"`; exit code `2` indicates `status: "invalid_input"`.

### Option B: Manual Fallback (When Script Execution Is Unavailable)

If the host environment cannot execute the scripts in `scripts/`, follow `references/rules-and-assumptions.md` directly and set `"execution_path": "manual_fallback"` in `meta`:

1. **Crowd density:** Apply `round((count / capacity) * 100, 1)` without clamping above `100%`. Only compute supplied zones in `supplied_data` mode. Emit congestion warnings (with non-safety disclaimer) at `>85%` and `>100%`.
2. **Queue wait times:**
   - When `queue_length` and `throughput_per_hour > 0` are known: `base_minutes = (queue_length / throughput_per_hour) * 60`, `±15%` heuristic band on the **base** estimate (`[max(0, floor(base * 0.85)), ceil(base * 1.15)]`), then add any phase modifier (`+3` halftime food, `+5` post-event gate) to **both** the rounded estimate and both range bounds.
   - When `queue_length` is omitted and zone occupancy is known, use the rough density-tier estimates (`low: 3 [2,4]`, `medium: 7 [5,8]`, `high: 13 [10,15]`) and add the phase modifier in the same way.
   - Clearly label manual arithmetic as less reliable than script execution.
3. **Routing limitations in manual fallback:**
   - **Do NOT claim exact route optimality** when you cannot execute Dijkstra's algorithm in `scripts/route_and_advise.py`.
   - For simple 1–2 hop queries, show the edges you inspected and label the result as **approximate**.
   - For complex or multi-hop graphs with competing congestion penalties, explicitly return a **limitation** explaining that reliable optimal pathfinding requires deterministic execution, rather than inventing an optimal route.

---

## Key Rules & Edge Penalties (Summary)

Full details live in `references/rules-and-assumptions.md`.

- **No silent fills:** Missing occupancy zones remain missing in `supplied_data` mode.
- **No clamping above 100%:** Preserve actual occupancy (e.g., `5500 / 5000 = 110.0%`).
- **Corridor-primary route penalties:** Each edge's crowd penalty uses `corridor_zone` primarily. Endpoint node zones are included **only** when the venue graph explicitly sets `"include_endpoint_zones": true` on that edge.
- **Baseline distance-only routing:** When no occupancy data applies to the graph, report `routing_mode: "baseline_distance_only"` and state clearly that no crowd data was available to evaluate detours.
- **Example topology label:** Always keep `topology_type: "synthetic_example"` and `is_real_venue: false` when using the embedded synthetic venue model.
- **Provenance & caveats:** Always preserve `meta.live_sensor_data: false`, `meta.is_estimate: true`, `meta.provenance`, `meta.assumptions`, and `meta.limitations`. Never fabricate latency metrics, confidence scores, or fake model names.

---

## Presenting Results to the User

1. State the operating mode (`supplied_data` vs. `simulation`) and execution path (`python_script` vs. `manual_fallback`).
2. Highlight any missing zones, unobserved route zones, warnings, or simulated values up front.
3. Present the calculated crowd density, route summary/mode, queue estimate (distinguishing `throughput_formula` vs. `density_tier_rough_estimate` vs. `unavailable`), and recommendation.
4. Provide the structured JSON payload when requested or useful for downstream tooling.
