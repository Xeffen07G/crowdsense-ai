# CrowdSense Venue Advisor — Rules, Formulas & Assumptions

This document captures the exact deterministic rules used by `scripts/` and serves as the reference for manual fallback execution when Python script execution is unavailable.

## 1. Operating Modes & Data Integrity

| Mode | Default? | Missing `zone_counts` behavior |
|---|---|---|
| `supplied_data` | Yes | Never fills missing zones. Computes only supplied zones and lists all remaining zones in `missing_zones`. |
| `simulation` | No (explicit opt-in) | Requires `event_phase`. Populates missing zones from `references/venue-model.json` `scenario_profiles[event_phase]`. Tags every generated zone `data_origin: "simulated_scenario_profile"` and sets `is_simulated: true`. |

## 2. Crowd Density Formulas & Thresholds

- **Occupancy percentage (never clamped at 100%):**
  `percentage = round((count / capacity) * 100, 1)`
  - Negative `count` or `capacity <= 0` is rejected with `invalid_input`.
  - Values above `100.0%` are preserved verbatim and flagged with `over_capacity: true`.
- **Density tiers:**
  - `low`: `percentage < 40.0`
  - `medium`: `40.0 <= percentage <= 70.0`
  - `high`: `percentage > 70.0`
- **Congestion warnings (NOT safety assessments):**
  - `> 85.0%` and `<= 100.0%`: `type: "high_density"` congestion warning.
  - `> 100.0%`: `type: "over_capacity"` congestion warning.
  - Thresholds are congestion indicators only. They never automatically imply that a zone is structurally, fire-, or crowd-safety unsafe.
- **Overall venue density:** Capacity-weighted mean over *observed zones only*:
  `overall_pct = round(sum(count) / sum(capacity_of_observed_zones) * 100, 1)`
  - `coverage_ratio = observed_zone_count / total_zone_count`.
- **Trend calculation:** Only computed when both `zone_counts[z]` and `previous_zone_counts[z]` are provided:
  - `delta = current_pct - previous_pct`
  - `delta > +2.0` -> `increasing`
  - `delta < -2.0` -> `decreasing`
  - otherwise -> `stable`
  - Missing prior count -> `unknown`.

## 3. Queue Wait-Time Estimation

- **`queue_length` definition:** Number of people waiting **ahead of the user** (non-negative integer).
- **Throughput formula (`throughput_formula`):**
  Used when `queue_length` is supplied AND `throughput_per_hour > 0`:
  - `base_minutes = (queue_length / throughput_per_hour) * 60`
  - `base_low = max(0, floor(base_minutes * 0.85))`
  - `base_high = ceil(base_minutes * 1.15)`
  - `phase_modifier_minutes`:
    - `halftime` + `service_type == "food"` -> `+3`
    - `post-event` + `service_type == "gate"` -> `+5`
    - all other combinations -> `0`
  - **Consistent application of phase modifier:** The modifier is applied **after** computing the base ±15% heuristic band, added to the rounded base estimate and **both** range bounds:
    - `estimated_minutes = round(base_minutes) + phase_modifier_minutes`
    - `range_minutes = [base_low + phase_modifier_minutes, base_high + phase_modifier_minutes]`
- **Rough density-tier estimate (`density_tier_rough_estimate`):**
  Used when `queue_length` is omitted, and zone occupancy is available (supplied or explicitly simulated):
  - `low`: base `3`, base range `[2, 4]`
  - `medium`: base `7`, base range `[5, 8]`
  - `high`: base `13`, base range `[10, 15]`
  - `phase_modifier_minutes` is added to the base estimate and both range bounds in the same way.
- **Zero or missing throughput:**
  - User-supplied `throughput_per_hour <= 0` -> `invalid_input` (`INVALID_THROUGHPUT`).
  - Missing service throughput (e.g., Restroom Block 1-4) -> cannot run `throughput_formula`; falls back to `density_tier_rough_estimate` if zone occupancy is available, or `unavailable` otherwise.
- **Assumptions & Limitations:**
  - Assumes steady FIFO single-line service at the stated `throughput_per_hour` with no balking/reneging.
  - The `±15%` uncertainty band and phase modifiers (`+3 min` halftime food, `+5 min` post-event gate) are **documented heuristic assumptions, not measured statistical accuracy**.
  - Does **not** account for bursty arrival rates, service interruptions (POS outages, restocking, shift changes), group orders, or live throughput changes.

## 4. Route Optimization & Penalty Calculation

- **Example topology disclaimer:** `references/venue-model.json` is marked `topology_type: "synthetic_example"` and `is_real_venue: false`. It is an illustrative graph, not a real venue map.
- **Primary zone for edge penalties:**
  - Each edge has a primary `corridor_zone` and an optional boolean `include_endpoint_zones` (default `false`).
  - **Only `corridor_zone` is checked by default.** Endpoint node zones are included **only** when `include_endpoint_zones` is explicitly `true` in the venue graph (e.g., entering a food court or VIP lounge directly). This prevents unrelated endpoint occupancy (such as a full seating bowl) from penalizing an entire concourse corridor.
- **Penalty multiplier (applied only to relevant zones with available data):**
  - No data available for any relevant zone -> `multiplier = 1.0` (baseline distance only).
  - `low` (`< 40%`) -> `1.0`
  - `medium` (`40-70%`) -> `1.35`
  - `high` (`> 70%` and `<= 85%`) -> `2.2`
  - `high` alert (`> 85%`) -> `3.5`
  - Effective edge cost: `weight = distance_m * max({1.0} ∪ {multiplier(z) for z in observed_relevant_zones})`.
- **Walk time:** `estimated_walk_minutes = 0` when `origin == destination`, else `max(1, round(total_distance_m / walk_speed_mps / 60))` (`walk_speed_mps = 1.2`).
- **Routing mode labels:**
  - `baseline_distance_only`: No relevant crowd data available; ordinary shortest-distance path.
  - `crowd_weighted_same_as_baseline`: Crowd data was available and the shortest-distance path remained optimal.
  - `crowd_weighted_rerouted`: Crowd data caused a detour that avoided at least one known `high`-density zone (`congestion_avoided: true`).
  - `crowd_weighted_all_congested`: All valid paths pass through at least one known `high`-density zone.

## 5. Custom Venue Graph Format

Users may override the synthetic example topology via `--venue path/to/venue.json` or the `custom_venue_graph` input field:

```json
{
  "topology_type": "user_supplied",
  "is_real_venue": true,
  "walk_speed_mps": 1.2,
  "nodes": [{ "id": "Gate A", "zone": "Entry Plaza" }],
  "edges": [
    {
      "from": "Gate A",
      "to": "Concourse South",
      "distance_m": 45,
      "corridor_zone": "Concourse South",
      "include_endpoint_zones": false
    }
  ]
}
```
All `edges` must reference defined `nodes` and have `distance_m >= 0`.
