"""Opt-in response projection for operator route comparisons."""

from datetime import datetime, timedelta
from fractions import Fraction
from math import ceil, floor

from pydantic import BaseModel

from app.engines.destinations import bind_destinations, unique_nodes
from app.engines.explanations import STRATEGIES, BlockCode, Outcome, Strategy, compare_routes
from app.forecasts.repository import StoredRoadClock
from app.geodata.models import EntityId, UtcTime
from app.routes import RouteFound, RouteRequest, RouteUnavailable, _conservative_float, resolve_origin, route_departure


class BlockingEvidence(BaseModel, extra="forbid"):
    code: BlockCode
    edge_id: EntityId
    exit_time: UtcTime | None = None
    hazard_arrival_time: UtcTime | None = None
    margin_s: float | None = None


class StrategyComparison(BaseModel, extra="forbid"):
    strategy: Strategy
    outcome: Outcome
    duration_s: int | None = None
    # Metres of the variant's computed path; present whenever the variant has one (route_found or a blocked path).
    distance_m: float | None = None
    minimum_time_margin_s: float | None = None
    first_blocking_constraint: BlockingEvidence | None = None


class RouteExplanation(BaseModel, extra="forbid"):
    destination_id: EntityId | None = None
    comparisons: tuple[StrategyComparison, ...]


def _diagnostic_time(reference: datetime, offset: Fraction, *, upward: bool) -> datetime | None:
    microseconds = offset * 1_000_000
    try:
        return reference + timedelta(microseconds=ceil(microseconds) if upward else floor(microseconds))
    except OverflowError:
        return None


def explain_route(
    command: RouteRequest, clock: StoredRoadClock | None, outcome: RouteFound | RouteUnavailable, margin_s: float,
    attach_m: float = 0,
) -> RouteExplanation:
    unavailable = RouteExplanation(comparisons=tuple(
        StrategyComparison(strategy=strategy, outcome="not_evaluated") for strategy in STRATEGIES
    ))
    if clock is None:
        return unavailable
    snapshot = clock.snapshot
    _, _, departure_s = route_departure(command.departure_time, clock.reference_time)
    if not 0 <= departure_s <= clock.horizon_s:
        return unavailable
    resolved = resolve_origin(command, clock, departure_s, attach_m)
    if isinstance(resolved, str):
        return unavailable
    origin, _ = resolved
    node_at = unique_nodes(clock.graph)
    destination_id = outcome.destination.destination_id if isinstance(outcome, RouteFound) else command.destination_id
    goals, _ = bind_destinations(snapshot.destinations, node_at, snapshot.inputs.scenario_type, destination_id)
    if not goals or origin in goals:
        return unavailable
    goal, destination = min(goals.items(), key=lambda item: item[1].destination_id)
    comparisons = []
    for comparison in compare_routes(
        clock.graph, clock.edges, origin, goal, departure_s, clock.horizon_s, margin_s, command.travel_mode,
    ):
        blocker = comparison.first_block
        evidence = None
        if blocker is not None:
            evidence = BlockingEvidence(
                code=blocker.code, edge_id=blocker.edge_id,
                exit_time=_diagnostic_time(clock.reference_time, blocker.exit_s, upward=True),
                hazard_arrival_time=_diagnostic_time(clock.reference_time, blocker.hazard_s, upward=False)
                if blocker.hazard_s is not None else None,
                margin_s=margin_s if blocker.code == "hazard_deadline" else None,
            )
        try:
            gap = _conservative_float(comparison.minimum_margin_s) if comparison.minimum_margin_s is not None else None
        except OverflowError:
            gap = None
        comparisons.append(StrategyComparison(
            strategy=comparison.strategy, outcome=comparison.outcome,
            duration_s=ceil(comparison.duration_s) if comparison.duration_s is not None else None,
            distance_m=comparison.distance_m,
            minimum_time_margin_s=gap, first_blocking_constraint=evidence,
        ))
    return RouteExplanation(destination_id=destination.destination_id, comparisons=tuple(comparisons))
