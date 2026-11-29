"""Operator comparisons for a single pinned route request in its travel mode."""

from dataclasses import dataclass
from fractions import Fraction
from math import fsum
from typing import Literal

from app.engines.contracts import RoadClockEdge
from app.engines.routing import RoutePath, Transition, TravelMode, baseline_path, earliest_route, mode_transitions
from app.geodata.models import RoadEdge, RoadNetwork


Strategy = Literal["fastest", "static", "adaptive"]
Outcome = Literal["route_found", "no_route", "insufficient_data", "not_evaluated"]
BlockCode = Literal["horizon_exceeded", "coverage_unknown", "already_affected", "hazard_deadline"]
STRATEGIES: tuple[Strategy, ...] = ("fastest", "static", "adaptive")


@dataclass(frozen=True)
class BlockingConstraint:
    code: BlockCode
    edge_id: str
    exit_s: Fraction
    hazard_s: Fraction | None


@dataclass(frozen=True)
class Comparison:
    strategy: Strategy
    outcome: Outcome
    duration_s: Fraction | None = None
    minimum_margin_s: Fraction | None = None
    first_block: BlockingConstraint | None = None
    # Metres of the computed path (sum of its edge lengths, as RoutePath.distance_m); None without a path.
    distance_m: float | None = None


def _reassess(
    strategy: Strategy, path: tuple[RoadEdge, ...] | None, by_id: dict[str, Transition],
    departure_s: Fraction, horizon_s: int, margin: Fraction,
) -> Comparison:
    if path is None:
        return Comparison(strategy, "no_route")
    first_block = minimum_margin = None
    exit_s = departure_s
    for edge in path:
        transition = by_id[edge.edge_id]
        exit_s += transition.travel_s
        hazard_s = Fraction(0) if transition.affected else None
        if transition.latest_exit_s is not None:
            hazard_s = transition.latest_exit_s + margin
        if hazard_s is not None:
            gap = hazard_s - exit_s
            minimum_margin = gap if minimum_margin is None else min(minimum_margin, gap)
        if first_block is not None:
            continue
        code: BlockCode | None = None
        if exit_s > horizon_s:
            code = "horizon_exceeded"
        elif transition.affected:
            code = "already_affected"
        elif transition.unknown:
            code = "coverage_unknown"
        elif transition.latest_exit_s is not None and exit_s >= transition.latest_exit_s:
            code = "hazard_deadline"
        if code is not None:
            first_block = BlockingConstraint(code, edge.edge_id, exit_s, hazard_s)
    outcome: Outcome = "route_found"
    if first_block is not None:
        outcome = "insufficient_data" if first_block.code in ("horizon_exceeded", "coverage_unknown") else "no_route"
    return Comparison(
        strategy, outcome, exit_s - departure_s, minimum_margin, first_block, fsum(edge.length_m for edge in path),
    )


def compare_routes(
    graph: RoadNetwork, exposures: tuple[RoadClockEdge, ...], origin: str, goal: str,
    departure_s: Fraction, horizon_s: int, margin_s: float, mode: TravelMode = "driving",
) -> tuple[Comparison, ...]:
    transitions = mode_transitions(graph, exposures, margin_s, mode)
    if transitions is None or origin == goal or not 0 <= departure_s <= horizon_s:
        return tuple(Comparison(strategy, "not_evaluated") for strategy in STRATEGIES)
    by_id = {transition.edge.edge_id: transition for transition in transitions}
    margin = Fraction(margin_s)
    static_edges = tuple(
        transition for transition in transitions if not transition.affected and (
            transition.latest_exit_s is None or departure_s < transition.latest_exit_s + margin
        )
    )
    fastest = baseline_path(graph, transitions, origin, goal, departure_s)
    static = baseline_path(graph, static_edges, origin, goal, departure_s)
    adaptive = earliest_route(graph, exposures, origin, {goal}, departure_s, horizon_s, margin_s, mode)
    return (
        _reassess("fastest", fastest, by_id, departure_s, horizon_s, margin),
        _reassess("static", static, by_id, departure_s, horizon_s, margin),
        Comparison(
            "adaptive", "route_found", adaptive.duration_s, adaptive.minimum_margin_s, distance_m=adaptive.distance_m,
        )
        if isinstance(adaptive, RoutePath) else Comparison("adaptive", adaptive),
    )
