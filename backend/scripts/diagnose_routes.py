"""Diagnose why route requests end in insufficient_data / no_route. Read-only: it never changes engine behaviour.

Talks to a running backend over HTTP (live fires, live guidance, forecasts, route options) and opens the same private
SQLite store to load the sealed Road Clock of each completed forecast. For every route request it replays the
decision of app.routes._evaluate_route / _choose_route step by step and records which branch produced the outcome.
When the strict Road Clock search fails but the relaxed one succeeds, it reconstructs the relaxed path and lists the
edges that blocked the strict search (unknown with their Road Clock reason, or exit after the forecast horizon).

Usage (backend running with WHICH_WAY_LIVE_FIRES=1 and the same WHICH_WAY_PRIVATE_DIR):

    python scripts/diagnose_routes.py --base http://127.0.0.1:18881 --private <private dir> --out diag.json \
        [--fires 8] [--seed 1] [--skip-live] [--skip-bundled]
"""

import argparse
import json
import math
import random
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from heapq import heappop, heappush
from pathlib import Path

from app.engines.destination_safety import classify_destinations
from app.engines.destinations import bind_destinations, unique_nodes
from app.engines.routing import earliest_route, mode_transitions, outgoing_from, reconstruct, supports_mode
from app.forecasts.repository import ForecastRepository
from app.routes import UNMATCHED_ORIGIN, RouteOrigin, RouteRequest, resolve_origin, route_departure

ATTACH_M = 1500.0
MARGIN_S = 60.0


# ---------------------------------------------------------------- HTTP

def call(base: str, method: str, path: str, body=None, timeout=90):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read())
        except ValueError:
            return error.code, None


def wait_forecast(base: str, forecast_id: str, limit_s: float = 300) -> dict | None:
    end = time.monotonic() + limit_s
    while time.monotonic() < end:
        _, job = call(base, "GET", f"/api/forecasts/{forecast_id}")
        if job and job.get("status") in ("completed", "failed"):
            return job
        time.sleep(1)
    return None


def utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def offset(position, distance_m: float, bearing_deg: float):
    lon, lat = position
    dy = distance_m * math.cos(math.radians(bearing_deg)) / 110_574.0
    dx = distance_m * math.sin(math.radians(bearing_deg)) / (111_320.0 * math.cos(math.radians(lat)))
    return (round(lon + dx, 6), round(lat + dy, 6))


def metres(a, b) -> float:
    lat = math.radians((a[1] + b[1]) / 2)
    return math.hypot((a[0] - b[0]) * 111_320.0 * math.cos(lat), (a[1] - b[1]) * 110_574.0)


# ---------------------------------------------------------------- engine replay

def search_variant(outgoing, origin, goals, departure_s, horizon_s, *, allow_unknown: bool, enforce_horizon: bool):
    """Same as routing._search, with the two relaxations controlled separately."""
    queue = [(departure_s, origin)]
    earliest = {origin: departure_s}
    previous: dict[str, str] = {}
    while queue:
        entry_s, node = heappop(queue)
        if entry_s != earliest[node]:
            continue
        if node in goals:
            return node, entry_s, previous
        for transition in outgoing.get(node, ()):
            exit_s = entry_s + transition.travel_s
            if transition.unknown and not allow_unknown:
                continue
            if enforce_horizon and exit_s > horizon_s:
                continue
            if transition.latest_exit_s is not None and exit_s >= transition.latest_exit_s:
                continue
            target = transition.edge.to_node_id
            if target not in earliest or exit_s < earliest[target]:
                earliest[target] = exit_s
                previous[target] = transition.edge.edge_id
                heappush(queue, (exit_s, target))
    return None


def plain_reachable(graph, origin, mode) -> set[str]:
    """Nodes reachable from origin in the mode ignoring every hazard (pure topology)."""
    transitions = mode_transitions(graph, tuple(_ok(edge.edge_id) for edge in graph.edges), 0.0, mode) or ()
    out = outgoing_from(transitions)
    seen, stack = {origin}, [origin]
    while stack:
        node = stack.pop()
        for transition in out.get(node, ()):
            if transition.edge.to_node_id not in seen:
                seen.add(transition.edge.to_node_id)
                stack.append(transition.edge.to_node_id)
    return seen


def _ok(edge_id):
    from app.engines.contracts import RoadClockEdge
    return RoadClockEdge(edge_id, "not_affected_within_horizon", None, None)


def explain_search(clock, origin, goals: set[str], departure_s, mode) -> dict:
    """Outcome of earliest_route for goals plus, when it is not a path, what blocked the strict search."""
    result = earliest_route(clock.graph, clock.edges, origin, goals, departure_s, clock.horizon_s, MARGIN_S, mode)
    info: dict = {"outcome": result if isinstance(result, str) else "path", "goals": len(goals)}
    if not isinstance(result, str):
        info["arrival_s"] = float(departure_s + result.duration_s)
        return info
    transitions = mode_transitions(clock.graph, clock.edges, MARGIN_S, mode)
    if transitions is None:
        info["why"] = "mode_transitions_invalid"
        return info
    out = outgoing_from(tuple(item for item in transitions if not item.affected))
    strict = search_variant(out, origin, goals, departure_s, clock.horizon_s, allow_unknown=False, enforce_horizon=True)
    if strict is not None:
        info["why"] = "strict_found_but_replay_failed"
        return info
    only_unknown = search_variant(out, origin, goals, departure_s, clock.horizon_s, allow_unknown=True, enforce_horizon=True)
    only_horizon = search_variant(out, origin, goals, departure_s, clock.horizon_s, allow_unknown=False, enforce_horizon=False)
    both = search_variant(out, origin, goals, departure_s, clock.horizon_s, allow_unknown=True, enforce_horizon=False)
    info["relaxed_unknown_only"] = only_unknown is not None
    info["relaxed_horizon_only"] = only_horizon is not None
    info["relaxed_both"] = both is not None
    if both is None:
        info["why"] = "no_path_even_relaxed"
        return info
    goal, arrival, previous = only_unknown or both
    chain = reconstruct(clock.graph, previous, origin, goal) or ()
    by_id = {item.edge_id: item for item in clock.edges}
    exit_s = departure_s
    blockers = Counter()
    first_unknown_m = None
    travelled = 0.0
    trans = {item.edge.edge_id: item for item in transitions}
    for edge in chain:
        exit_s += trans[edge.edge_id].travel_s
        exposure = by_id[edge.edge_id]
        if exposure.availability_status == "unknown":
            blockers[f"unknown:{exposure.reason}"] += 1
            if first_unknown_m is None:
                first_unknown_m = round(travelled)
        if exit_s > clock.horizon_s:
            blockers["exit_after_horizon"] += 1
        travelled += edge.length_m
    info["why"] = "relaxed_only"
    info["relaxed_path_edges"] = len(chain)
    info["relaxed_path_m"] = round(travelled)
    info["relaxed_arrival_s"] = float(arrival)
    info["blockers"] = dict(blockers)
    info["first_unknown_after_m"] = first_unknown_m
    return info


def diagnose(clock, origin_position, departure_time: str, mode: str) -> dict:
    """Replay app.routes._evaluate_route / _choose_route and name the branch."""
    command = RouteRequest(
        incident_id="incident_diag", forecast_id=clock.forecast_id,
        origin=RouteOrigin(type="Point", coordinates=tuple(origin_position)), departure_time=departure_time,
        travel_mode=mode,
    )
    record: dict = {"mode": mode, "departure": departure_time}
    _, _, departure_s = route_departure(departure_time, clock.reference_time)
    record["departure_offset_s"] = float(departure_s)
    if not 0 <= departure_s <= clock.horizon_s:
        record["branch"] = "departure_outside_window"
        return record
    if not supports_mode(clock.graph, mode):
        record["branch"] = "mode_not_supported"
        return record
    resolved = resolve_origin(command, clock, departure_s, ATTACH_M)
    if isinstance(resolved, str):
        record["branch"] = "unmatched_origin" if resolved == UNMATCHED_ORIGIN else "origin_outside_road_network"
        return record
    origin, attached = resolved
    record["attach_m"] = round(attached.distance_m) if attached else 0
    snapshot = clock.snapshot
    goals, unmapped = bind_destinations(snapshot.destinations, unique_nodes(clock.graph), snapshot.inputs.scenario_type)
    record["destinations"] = len(snapshot.destinations)
    record["eligible_goals"] = len(goals)
    record["unmapped_destinations"] = unmapped
    if not goals:
        record["branch"] = "no_eligible_destinations"
        return record
    if origin in goals:
        record["branch"] = "origin_is_destination"
        return record
    safety = classify_destinations(clock.graph, clock.edges, goals)
    record["destination_safety"] = dict(Counter(item.status for item in safety.values()))
    reachable = plain_reachable(clock.graph, origin, mode)
    record["goals_topologically_reachable"] = sum(1 for node in goals if node in reachable)
    tiers = {
        "safe": {node for node in goals if safety[node].status == "safe_within_horizon"},
        "unknown": {node for node in goals if safety[node].status == "unknown"},
        "at_risk": {node for node in goals if safety[node].status == "at_risk"},
    }
    searches = {}
    for name, nodes in tiers.items():
        if nodes:
            searches[name] = explain_search(clock, origin, nodes, departure_s, mode)
    searches["all"] = explain_search(clock, origin, set(goals), departure_s, mode)
    record["searches"] = searches
    return record


def clock_summary(clock) -> dict:
    statuses = Counter(item.availability_status for item in clock.edges)
    reasons = Counter(item.reason for item in clock.edges if item.availability_status == "unknown")
    inputs = clock.snapshot.inputs
    lons = [node.position[0] for node in clock.graph.nodes]
    lats = [node.position[1] for node in clock.graph.nodes]
    return {
        "forecast_id": clock.forecast_id, "scenario_id": inputs.scenario_id, "type": inputs.scenario_type,
        "reference_time": utc(clock.reference_time), "horizon_s": clock.horizon_s,
        "bounds": list(inputs.bounds), "graph_bbox": [min(lons), min(lats), max(lons), max(lats)] if lons else None,
        "edges": len(clock.edges), "statuses": dict(statuses), "unknown_reasons": dict(reasons),
        "destinations": [
            {"id": item.destination_id, "name": item.name, "pos": list(item.position.coordinates),
             "verification": item.verification_status} for item in clock.snapshot.destinations
        ],
    }


# ---------------------------------------------------------------- scenarios

def fires(base: str, wanted: int, rng: random.Random, boxes=None) -> list[dict]:
    boxes = boxes or ["-10,35,20,60", "20,35,45,60", "20,60,45,71", "45,40,75,60", "75,40,105,60", "105,30,135,55",
             "45,25,75,40", "75,20,105,40", "-10,60,20,71", "105,55,135,70"]
    found = []
    for box in boxes:
        status, body = call(base, "GET", f"/api/live-fires?bbox={box}")
        if status != 200 or not body:
            continue
        for feature in (body.get("features") or {}).get("features", []):
            if feature["properties"]["confidence"] in ("nominal", "high"):
                found.append({"pos": tuple(feature["geometry"]["coordinates"]), "box": box, **feature["properties"]})
    by_cell = {}
    rng.shuffle(found)
    for item in found:
        cell = (round(item["pos"][0] / 2), round(item["pos"][1] / 2))
        by_cell.setdefault(cell, item)
    picked = list(by_cell.values())
    rng.shuffle(picked)
    return picked[:wanted], len(found)


def route_options(base, incident_id, forecast_id, origin, departure):
    return call(base, "POST", "/api/routes/options", {
        "incident_id": incident_id, "forecast_id": forecast_id,
        "origin": {"type": "Point", "coordinates": list(origin)}, "departure_time": departure,
    })


def evaluate_case(base, jobs, label, incident_id, forecast_id, origins, departures, cases):
    clock = jobs.load_road_clock(forecast_id)
    if clock is None:
        cases.append({"label": label, "error": "no_road_clock"})
        return None
    summary = clock_summary(clock)
    for origin_name, origin in origins:
        for dep_name, departure in departures(clock):
            status, body = route_options(base, incident_id, forecast_id, origin, departure)
            for mode in ("driving", "walking"):
                api = (body or {}).get(mode, {}) if status == 200 else {"status": f"http_{status}"}
                record = diagnose(clock, origin, departure, mode)
                record.update({
                    "label": label, "forecast_id": forecast_id, "origin_name": origin_name, "origin": list(origin),
                    "departure_name": dep_name, "api_status": api.get("status"),
                    "api_reason": api.get("reason"), "risk_level": (api.get("risk") or {}).get("level"), "risk_codes": [r["code"] for r in (api.get("risk") or {}).get("reasons", [])],
                })
                cases.append(record)
    return summary


def run_live(base, jobs, count, rng, out, boxes=None):
    picked, total = fires(base, count, rng, boxes)
    out["fires_seen"] = total
    for fire in picked:
        anchor = fire["pos"]
        point = offset(anchor, rng.uniform(800, 2800), rng.uniform(0, 360))
        started = time.monotonic()
        status, guidance = call(base, "POST", "/api/live-guidance", {"position": {"type": "Point", "coordinates": list(point)}})
        entry = {"anchor": anchor, "point": point, "http": status, "guidance": guidance, "box": fire["box"]}
        out["guidance"].append(entry)
        if status != 200 or guidance.get("status") not in ("ready", "pending"):
            entry["elapsed_s"] = round(time.monotonic() - started, 1)
            continue
        job = wait_forecast(base, guidance["forecast_id"])
        entry["elapsed_s"] = round(time.monotonic() - started, 1)
        entry["forecast_status"] = job and job.get("status")
        if not job or job["status"] != "completed":
            entry["forecast_error"] = job
            continue
        _, scenario = call(base, "GET", f"/api/scenarios/{guidance['scenario_id']}")
        starts = [(item["id"], tuple(item["position"]["coordinates"])) for item in (scenario or {}).get("demonstration_start_positions", [])]
        origins = [("guidance_point", point), *starts]
        origins += [(f"random_{i}", offset(anchor, rng.uniform(500, 3000), rng.uniform(0, 360))) for i in range(3)]

        def departures(clock):
            now = datetime.now(UTC)
            return [("reference", utc(clock.reference_time)), ("now", utc(now)), ("now+30min", utc(now + timedelta(minutes=30))),
                    ("now+90min", utc(now + timedelta(minutes=90))), ("now+150min", utc(now + timedelta(minutes=150)))]

        entry["clock"] = evaluate_case(base, jobs, guidance["scenario_id"], guidance["incident_id"], guidance["forecast_id"],
                                       origins, departures, out["cases"])


def run_bundled(base, jobs, rng, out):
    bundled = [
        ("scenario_demo_01", "source_demo_01", "observation_demo_01", "2026-11-27T12:00:00Z", 3600, 900),
        ("scenario_emsr435", "copernicus_emsr435_monit03", "emsr435_flame_1", "2020-04-23T19:00:00Z", 10800, 1800),
    ]
    for scenario_id, source_id, observation_id, reference, horizon, step in bundled:
        _, incident = call(base, "POST", "/api/incidents", {"scenario_id": scenario_id})
        _, accepted = call(base, "POST", f"/api/incidents/{incident['incident_id']}/forecasts", {
            "initial_observation": {"kind": "catalog_observation", "source_id": source_id, "observation_id": observation_id},
            "forecast_reference_time": reference, "forecast_horizon_s": horizon, "forecast_step_s": step,
        })
        job = wait_forecast(base, accepted["forecast_id"], 600)
        if not job or job["status"] != "completed":
            out["bundled"].append({"scenario": scenario_id, "error": job})
            continue
        _, scenario = call(base, "GET", f"/api/scenarios/{scenario_id}")
        clock = jobs.load_road_clock(accepted["forecast_id"])
        starts = [(item["id"], tuple(item["position"]["coordinates"])) for item in scenario.get("demonstration_start_positions", [])]
        nodes = [node.position for node in clock.graph.nodes]
        randoms = [(f"near_road_{i}", offset(rng.choice(nodes), rng.uniform(20, 300), rng.uniform(0, 360))) for i in range(8)]

        def departures(clock):
            ref = clock.reference_time
            return [("reference", utc(ref)), ("ref+15min", utc(ref + timedelta(minutes=15))),
                    ("ref+horizon/2", utc(ref + timedelta(seconds=clock.horizon_s // 2)))]

        summary = evaluate_case(base, jobs, scenario_id, incident["incident_id"], accepted["forecast_id"],
                                [*starts, *randoms], departures, out["cases"])
        out["bundled"].append({"scenario": scenario_id, "clock": summary})


def run_offline(jobs, database: Path, rng, out) -> None:
    """Replay every completed live forecast in the store without HTTP (api_status is the replayed outcome)."""
    import sqlite3
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "select forecast_id, scenario_id from forecasts where status = 'completed' and scenario_id like 'scenario_live%'"
        ).fetchall()
    from app.routes import evaluate_route
    for forecast_id, scenario_id in rows:
        clock = jobs.load_road_clock(forecast_id)
        if clock is None:
            continue
        inputs = clock.snapshot.inputs
        anchor = tuple(inputs.observations[0].geometry.coordinates)
        west, south, east, north = inputs.bounds
        origins = [(f"random_{i}", offset(anchor, rng.uniform(500, 3000), rng.uniform(0, 360))) for i in range(6)]
        origins.append(("bounds_centre", ((west + east) / 2, (south + north) / 2)))
        summary = clock_summary(clock)
        summary["anchor"] = anchor
        out["guidance"].append({"clock": summary})
        for origin_name, origin in origins:
            for minutes in (0, 30, 90, 150):
                departure = utc(clock.reference_time + timedelta(minutes=minutes))
                for mode in ("driving", "walking"):
                    command = RouteRequest(
                        incident_id="incident_diag", forecast_id=forecast_id,
                        origin=RouteOrigin(type="Point", coordinates=tuple(origin)), departure_time=departure, travel_mode=mode,
                    )
                    api = evaluate_route(command, clock, MARGIN_S, ATTACH_M)
                    record = diagnose(clock, origin, departure, mode)
                    record.update({
                        "label": scenario_id, "forecast_id": forecast_id, "origin_name": origin_name, "origin": list(origin),
                        "departure_name": f"ref+{minutes}min", "api_status": api.status,
                        "risk_level": api.risk.level if api.risk else None,
                        "risk_codes": [item.code for item in api.risk.reasons] if api.risk else [],
                    })
                    out["cases"].append(record)


def report(out) -> None:
    cases = [item for item in out["cases"] if "branch" in item or "searches" in item]
    print(f"cases: {len(cases)}")
    print("api status:", Counter(item.get("api_status") for item in cases))
    causes = Counter()
    for item in cases:
        causes[(item.get("label", "")[:18], item["mode"], cause_of(item))] += 1
    for key, value in sorted(causes.items()):
        print(value, key)


def cause_of(item) -> str:
    if item.get("api_status") == "route_found":
        return "route_found"
    if "branch" in item:
        return item["branch"]
    final = item["searches"]["all"]
    if final["outcome"] == "path":
        return "all_destinations_at_risk"
    if final.get("why") == "relaxed_only":
        blockers = "+".join(sorted(key.split(" ")[0] for key in final["blockers"]))
        return f"relaxed_only[{blockers}]"
    if final["outcome"] == "no_route" and item.get("unmapped_destinations"):
        return "no_route_with_unmapped_destination"
    return f"{final['outcome']}:{final.get('why')}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:18881")
    parser.add_argument("--private", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--fires", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--skip-live", action="store_true")
    parser.add_argument("--skip-bundled", action="store_true")
    parser.add_argument("--offline", action="store_true", help="replay completed live forecasts from the store only")
    parser.add_argument("--boxes", help="semicolon-separated W,S,E,N boxes for live fires")
    args = parser.parse_args()
    rng = random.Random(args.seed)
    jobs = ForecastRepository(Path(args.private) / "incidents.sqlite3")
    out = {"started": utc(datetime.now(UTC)), "guidance": [], "bundled": [], "cases": []}
    try:
        if args.offline:
            run_offline(jobs, Path(args.private) / "incidents.sqlite3", rng, out)
            args.skip_bundled = args.skip_live = True
        if not args.skip_bundled:
            run_bundled(args.base, jobs, rng, out)
        if not args.skip_live:
            run_live(args.base, jobs, args.fires, rng, out, args.boxes.split(";") if args.boxes else None)
    finally:
        Path(args.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    report(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
