"""Reproduce WW-08 synthetic controls and one-factor sensitivity without modifying the MVP."""

import argparse
import json
import platform
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter
from timeit import repeat

from app.engines.contracts import ForecastConfig, RoadClockEdge
from app.engines.deadlines import latest_departures
from app.engines.detection import detect
from app.engines.explanations import _reassess, compare_routes
from app.engines.forecast import ForecastParameters, forecast
from app.engines.road_clock import RoadClockParameters, plan
from app.engines.routing import RoutePath, baseline_path, driving_transitions, earliest_route
from app.geodata.models import HazardInputs, RoadEdge, RoadNetwork, RoadNode
from app.scenarios import load_demo


REFERENCE = datetime(2026, 11, 27, 12, tzinfo=UTC)
MARGIN = 60
REPEATS = 5
EXECUTIONS_PER_REPEAT = 200


@dataclass(frozen=True)
class TestLink:
    edge_id: str
    origin: str
    destination: str
    travel_s: float
    state: str = "not_affected_within_horizon"
    arrival_s: float | None = None
    burned: bool = False
    private: bool = False


def control_graph(*links: TestLink) -> tuple[RoadNetwork, tuple[RoadClockEdge, ...]]:
    points = {name: (24 + i / 1000, 49 + i / 1000) for i, name in enumerate("ABCD", 1)}
    edges = tuple(RoadEdge(
        edge_id=link.edge_id, from_node_id=link.origin, to_node_id=link.destination,
        coordinates=(points[link.origin], points[link.destination]), length_m=100, speed_m_s=10,
        travel_time_s=link.travel_s, speed_basis="synthetic", tags={"access": "private"} if link.private else {},
    ) for link in links)
    network = RoadNetwork(source_id="ww08_control", edges=edges, nodes=tuple(
        RoadNode(node_id=node, position=position) for node, position in points.items()
    ))
    clock = tuple(RoadClockEdge(
        link.edge_id, link.state, None, None,
        lower_bound_s=link.arrival_s, burned_area_restricted=link.burned,
    ) for link in links)
    return network, clock


def simple_paths(graph: RoadNetwork, origin: str, goals: set[str]):
    """Enumerate paths without using either production search. Controls have four nodes."""
    pending = [(origin, frozenset({origin}), ())]
    while pending:
        node, seen, path = pending.pop()
        if path and node in goals:
            yield path
        for edge in graph.edges:
            if edge.from_node_id == node and edge.to_node_id not in seen:
                pending.append((edge.to_node_id, seen | {edge.to_node_id}, (*path, edge)))


def violations(edge: RoadEdge, state: RoadClockEdge, end: Fraction, horizon: int, *, optimistic: bool = False):
    if edge.tags.get("access") == "private" or state.burned_area_restricted:
        yield "independent_access_restriction"
    if end > horizon:
        yield "horizon_exceeded"
    if state.availability_status == "already_affected":
        yield "already_affected"
    if state.availability_status == "unknown" and not optimistic:
        yield "coverage_unknown"
    if state.availability_status == "predicted_affected" and end + MARGIN >= Fraction(state.lower_bound_s):
        yield "hazard_deadline"


def replay(path: tuple[RoadEdge, ...], clock: dict[str, RoadClockEdge], departure: Fraction,
           horizon: int, *, optimistic: bool = False):
    failures = []
    gaps = []
    end = departure
    for edge in path:
        end += Fraction(edge.travel_time_s)
        state = clock[edge.edge_id]
        failures.extend((edge.edge_id, reason) for reason in violations(edge, state, end, horizon, optimistic=optimistic))
        if state.availability_status == "already_affected":
            gaps.append(-end)
        if state.availability_status == "predicted_affected":
            gaps.append(Fraction(state.lower_bound_s) - end)
    return end - departure, min(gaps) if gaps else None, failures


def routing_control() -> dict:
    graph, clock = control_graph(
        TestLink("burned", "A", "D", 1, "unknown", burned=True),
        TestLink("direct", "A", "D", 5, "already_affected"),
        TestLink("ab", "A", "B", 10),
        TestLink("bd", "B", "D", 10, "predicted_affected", 80),
        TestLink("ac", "A", "C", 15.25),
        TestLink("cd", "C", "D", 15.5, "predicted_affected", 100.5),
    )
    by_id = {state.edge_id: state for state in clock}
    horizon, departure = 200, Fraction(0)
    paths = tuple(simple_paths(graph, "A", {"D"}))
    assert len(paths) == 4
    reported = compare_routes(graph, clock, "A", "D", departure, horizon, MARGIN)

    def time_candidate(strategy):
        if strategy == "adaptive":
            return earliest_route(graph, clock, "A", {"D"}, departure, horizon, MARGIN)
        transitions = driving_transitions(graph, clock, MARGIN)
        by_transition = {item.edge.edge_id: item for item in transitions}
        if strategy == "static":
            transitions = tuple(item for item in transitions if not item.affected and (
                item.exposure.lower_bound_s is None or departure < item.exposure.lower_bound_s
            ))
        path = baseline_path(graph, transitions, "A", "D", departure)
        comparison = _reassess(strategy, path, by_transition, departure, horizon, Fraction(MARGIN))
        return path, comparison

    result = []
    for comparison in reported:
        candidates = [path for path in paths if not any(by_id[edge.edge_id].burned_area_restricted for edge in path)]
        if comparison.strategy == "static":
            candidates = [path for path in candidates if not any(
                by_id[edge.edge_id].availability_status == "already_affected"
                or (by_id[edge.edge_id].lower_bound_s is not None and by_id[edge.edge_id].lower_bound_s <= departure)
                for edge in path
            )]
        elif comparison.strategy == "adaptive":
            candidates = [path for path in candidates if not replay(path, by_id, departure, horizon)[2]]
        expected = min(candidates, key=lambda path: sum(Fraction(edge.travel_time_s) for edge in path))
        observed = time_candidate(comparison.strategy)
        if comparison.strategy == "adaptive":
            assert isinstance(observed, RoutePath) and observed.edge_ids == tuple(edge.edge_id for edge in expected)
        else:
            assert observed == (expected, comparison)
        duration, gap, failures = replay(expected, by_id, departure, horizon)
        assert comparison.duration_s == duration and comparison.minimum_margin_s == gap
        first = comparison.first_block
        assert ((first.edge_id, first.code) if first else None) == (failures[0] if failures else None)
        time_candidate(comparison.strategy)
        samples = repeat(lambda: time_candidate(comparison.strategy), repeat=REPEATS, number=EXECUTIONS_PER_REPEAT)
        result.append({
            "strategy": comparison.strategy, "edge_ids": tuple(edge.edge_id for edge in expected),
            "outcome": comparison.outcome, "duration_s": float(duration),
            "violations": [{"edge_id": edge, "code": code} for edge, code in failures],
            "minimum_time_margin_s": float(gap) if gap is not None else None,
            "first_blocking_constraint": first.code if first else None,
            "median_compute_ms": median(samples) / EXECUTIONS_PER_REPEAT * 1000,
        })
    return {"nodes": len(graph.nodes), "directed_edges": len(graph.edges), "simple_paths": len(paths),
            "departure_offset_s": 0, "horizon_s": horizon, "margin_s": MARGIN, "strategies": result}


def zero_trip_supported(graph, by_id, node, departure, horizon, *, optimistic=False):
    incident = [edge for edge in graph.edges if node in (edge.from_node_id, edge.to_node_id)]
    return (not incident and optimistic) or any(
        not tuple(violations(edge, by_id[edge.edge_id], departure, horizon, optimistic=optimistic)) for edge in incident
    )


def deadline_controls() -> dict:
    controls = (
        ("strict_fractional_edges", {"D"}, 30, 0, (
            TestLink("ab", "A", "B", 2.5), TestLink("bd", "B", "D", 3.5, "predicted_affected", 76),
        )),
        ("inclusive_tie_two_goals", {"B", "C"}, 20, 0, (
            TestLink("ab", "A", "B", 2, "predicted_affected", 72), TestLink("ac", "A", "C", 10),
        )),
        ("unknown_shortcut_changes_deadline", {"D"}, 30, 0, (
            TestLink("known", "A", "D", 7), TestLink("unknown", "A", "D", 1, "unknown"),
        )),
        ("unknown_shortcut_same_whole_second", {"D"}, 10, 0, (
            TestLink("known", "A", "D", 5.2), TestLink("unknown", "A", "D", 5.1, "unknown"),
        )),
        ("burned_and_private_excluded", {"D"}, 30, 0, (
            TestLink("known", "A", "D", 7), TestLink("burned", "A", "D", 1, "unknown", burned=True),
            TestLink("private", "B", "D", 1, "unknown", private=True),
        )),
        ("isolated_destination", {"D"}, 10, 0, (TestLink("ab", "A", "B", 2),)),
        ("subsecond_reference", {"D"}, 30, 250_000, (TestLink("ad", "A", "D", 2, "predicted_affected", 72),)),
    )
    rows = []
    for name, goals, horizon, microseconds, links in controls:
        graph, exposures = control_graph(*links)
        reference = REFERENCE + timedelta(microseconds=microseconds)
        subsecond = Fraction(microseconds, 1_000_000)
        by_id = {item.edge_id: item for item in exposures}
        # The oracle replays node-incident edges only; the controls' nodes lie closer than the destination
        # safety radius, so it is disabled here (it is covered by tests/test_destination_safety.py).
        actual = latest_departures(graph, exposures, goals, reference, horizon, MARGIN, safety_radius_m=0)
        for item in actual:
            node = item.node_id
            paths = tuple(simple_paths(graph, node, goals))

            def possible(offset, *, optimistic=False):
                return (
                    node in goals and zero_trip_supported(graph, by_id, node, offset, horizon, optimistic=optimistic)
                ) or any(not replay(path, by_id, offset, horizon, optimistic=optimistic)[2] for path in paths)

            seconds = range(1 if microseconds else 0, horizon + 1)
            sure = max((t for t in seconds if possible(t - subsecond)), default=None)
            maybe = max((t for t in seconds if possible(t - subsecond, optimistic=True)), default=None)
            status = "insufficient_data" if sure != maybe else "no_route" if sure is None else "deadline_known"
            assert item.status == status, (name, item, sure, maybe)
            boundary = None
            if status == "deadline_known":
                assert item.latest_departure == REFERENCE + timedelta(seconds=sure)
                checks = []
                for second in (sure, sure + 1):
                    offset = second - subsecond
                    zero = 0 <= offset <= horizon and node in goals and zero_trip_supported(graph, by_id, node, offset, horizon)
                    trip = earliest_route(graph, exposures, node, goals - {node}, offset, horizon, MARGIN)
                    checks.append(("supported_zero_trip" if zero else
                                   "route_found" if isinstance(trip, RoutePath) else trip))
                assert checks[0] in ("supported_zero_trip", "route_found")
                assert checks[1] not in ("supported_zero_trip", "route_found")
                boundary = {"at_deadline": checks[0], "next_second": checks[1]}
            rows.append({
                "case": name, "node": node, "status": status, "eligible_destination": node in goals,
                "oracle_supported_utc_second": sure, "oracle_optimistic_utc_second": maybe,
                "latest_departure_time": item.latest_departure.isoformat() if item.latest_departure else None,
                "forward_boundary": boundary,
            })
    return {"cases": len(controls), "node_results": rows}


@dataclass(frozen=True)
class DemoParameters:
    base_rate_m_s: float = 0.5
    wind_from_deg: float = 270
    buffer_radius_m: float = 30
    temporal_margin_s: float = 60
    driving_speed_m_s: float = 10


def sensitivity() -> dict:
    baseline = DemoParameters()
    variations = {
        "base_rate_m_s": (0.4, 0.6), "wind_from_deg": (0, 180), "buffer_radius_m": (15, 60),
        "temporal_margin_s": (30, 120), "driving_speed_m_s": (5, 15),
    }
    settings = [("baseline", baseline)] + [
        (key, replace(baseline, **{key: value})) for key, values in variations.items() for value in values
    ]
    original = load_demo()
    inputs = original.inputs
    reference = inputs.forecast_reference_time
    config = ForecastConfig(reference, horizon_s=3600, step_s=900)
    origin, goal, departure = "demo_node_1", "demo_node_3", Fraction(2100)
    rows = []
    for factor, parameters in settings:
        original_data = inputs.model_dump()
        original_data["wind"]["wind_from_deg"] = parameters.wind_from_deg
        for edge in original_data["road_network"]["edges"]:
            edge["speed_m_s"] = parameters.driving_speed_m_s
            edge["travel_time_s"] = edge["length_m"] / parameters.driving_speed_m_s
        experiment = HazardInputs.model_validate(original_data)
        started = perf_counter()
        detection = detect(experiment, experiment.observations[0], reference)
        detected = perf_counter()
        modeled = forecast(detection, experiment, config, parameters=ForecastParameters(base_rate_m_s=parameters.base_rate_m_s))
        forecasted = perf_counter()
        clock = plan(modeled, experiment.road_network, original.evacuation_points, config,
                     parameters=RoadClockParameters(exposure_buffer_m=parameters.buffer_radius_m))
        clocked = perf_counter()
        result = earliest_route(experiment.road_network, clock.road_clock, origin, {goal}, departure,
                                config.horizon_s, parameters.temporal_margin_s)
        routed = perf_counter()
        deadlines = latest_departures(experiment.road_network, clock.road_clock, {goal}, reference,
                                      config.horizon_s, parameters.temporal_margin_s)
        finished = perf_counter()
        start = next(item for item in deadlines if item.node_id == origin)
        found = isinstance(result, RoutePath)
        rows.append({
            "changed_factor": factor, "parameters": asdict(parameters), "modeled_rates_m_s": asdict(modeled.metadata.rates),
            "edge_contacts": [{
                "edge_id": item.edge_id, "status": item.availability_status, "lower_s": item.lower_bound_s,
                "upper_s": item.upper_bound_s, "reason": item.reason,
            } for item in clock.road_clock],
            "route_status": "route_found" if found else result,
            "route_duration_s": float(result.duration_s) if found else None,
            "minimum_time_margin_s": float(result.minimum_margin_s) if found and result.minimum_margin_s is not None else None,
            "latest_departure_status": start.status,
            "latest_departure_offset_s": (start.latest_departure - reference).total_seconds() if start.latest_departure else None,
            "elapsed_ms": {key: 1000 * (end - begin) for key, begin, end in (
                ("detection", started, detected), ("forecast", detected, forecasted),
                ("road_clock", forecasted, clocked), ("route", clocked, routed), ("deadlines", routed, finished),
            )},
        })
    return {"scenario_id": inputs.scenario_id, "provenance": "synthetic", "model": "M1", "wind_speed_m_s": inputs.wind.wind_speed_m_s,
            "reference_time": reference.isoformat(), "horizon_s": config.horizon_s, "step_s": config.step_s,
            "departure_offset_s": int(departure), "origin": origin, "goal": goal, "runs": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = {
        "environment": {"system": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
                        "numpy": version("numpy"), "shapely": version("shapely"), "pyproj": version("pyproj")},
        "timing_protocol": {"repeats": REPEATS, "executions_per_strategy_per_repeat": EXECUTIONS_PER_REPEAT},
        "routing_control": routing_control(), "deadline_controls": deadline_controls(), "sensitivity": sensitivity(),
    }
    body = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(body, encoding="utf-8", newline="\n")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
