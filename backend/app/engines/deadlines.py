"""Latest supported whole-second departure labels on the directed road graph.

The published deadlines are for driving only: they use driving transitions (``travel_time_s`` on drivable edges).
Walking routes are evaluated per request by the route engine; walkers need earlier departures than these labels.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from heapq import heappop, heappush
from math import ceil, floor

from app.engines.contracts import EvacuationDeadline, RoadClockEdge
from app.engines.destination_safety import SAFETY_RADIUS_M, classify_destinations
from app.engines.routing import Transition, driving_transitions
from app.geodata.models import RoadNetwork


@dataclass(frozen=True, order=True)
class Bound:
    offset_s: Fraction
    inclusive: bool

    def subtract(self, time_s: Fraction) -> "Bound":
        return Bound(self.offset_s - time_s, self.inclusive)


def _latest(
    transitions: tuple[Transition, ...], goals: set[str], isolated: set[str], horizon_s: int, *, optimistic: bool,
    arrival_caps: dict[str, Fraction] | None = None,
) -> dict[str, Bound]:
    horizon = Bound(Fraction(horizon_s), True)
    zero = Bound(Fraction(0), True)
    incoming: dict[str, list[tuple[Transition, Bound]]] = defaultdict(list)
    # With no local road exposure, an isolated destination is only an optimistic seed.
    labels = {node: horizon for node in (goals & isolated)} if optimistic else {}
    for transition in transitions:
        if transition.affected or (transition.unknown and not optimistic):
            continue
        edge = transition.edge
        limit = horizon
        if transition.latest_exit_s is not None:
            limit = min(horizon, Bound(transition.latest_exit_s, False))
        if limit < zero:
            continue
        incoming[edge.to_node_id].append((transition, limit))
        # An incident edge certifies the node only within that edge's supported time window.
        for node in (edge.from_node_id, edge.to_node_id):
            if node in goals:
                labels[node] = max(labels.get(node, zero), limit)

    # An at-risk destination counts only for arrivals that leave the modeled hazard ample time to reach it.
    for node, cap in (arrival_caps or {}).items():
        if node in labels:
            capped = min(labels[node], Bound(cap, True))
            if capped < zero:
                del labels[node]
            else:
                labels[node] = capped

    queue: list[tuple[Fraction, bool, str]] = []

    def push(node: str, label: Bound) -> None:
        heappush(queue, (-label.offset_s, not label.inclusive, node))

    for node, label in labels.items():
        push(node, label)
    while queue:
        offset, open_bound, node = heappop(queue)
        bound = Bound(-offset, not open_bound)
        if labels[node] != bound:
            continue
        for transition, limit in incoming.get(node, ()):
            predecessor = transition.edge.from_node_id
            candidate = min(bound, limit).subtract(transition.travel_s)
            if candidate >= zero and (predecessor not in labels or candidate > labels[predecessor]):
                labels[predecessor] = candidate
                push(predecessor, candidate)
    return labels


def _whole_second(bound: Bound | None, reference_fraction: Fraction) -> int | None:
    if bound is None:
        return None
    time = bound.offset_s + reference_fraction
    whole = floor(time) if bound.inclusive else ceil(time) - 1
    return whole if whole >= reference_fraction else None


def latest_departures(
    graph: RoadNetwork, exposures: tuple[RoadClockEdge, ...], goals: set[str],
    reference_time: datetime, horizon_s: int, margin_s: float, *, unresolved_goals: bool = False,
    safety_radius_m: float = SAFETY_RADIUS_M,
) -> tuple[EvacuationDeadline, ...]:
    """Latest departures that reach a destination the routing policy would accept.

    A destination predicted to be reached by the hazard (on any road within SAFETY_RADIUS_M of it) is accepted only
    for arrivals at least the margin before that hazard: the same hard limit routing never relaxes, so a deadline
    never points to a destination the route engine would refuse. Routing additionally prefers safe destinations.
    """
    transitions = driving_transitions(graph, exposures, margin_s)
    if transitions is None or not goals or horizon_s <= 0:
        return tuple(EvacuationDeadline(node.node_id, "insufficient_data", None) for node in graph.nodes)
    all_nodes = {node.node_id for node in graph.nodes}
    touched = {node for edge in graph.edges for node in (edge.from_node_id, edge.to_node_id)}
    isolated = all_nodes - touched
    safety = classify_destinations(graph, exposures, goals, safety_radius_m)
    clearance = Fraction(margin_s)
    caps = {
        node: Fraction(item.hazard_s) - clearance for node, item in safety.items()
        if item.status == "at_risk" and item.hazard_s is not None
    }
    certain = _latest(transitions, goals, isolated, horizon_s, optimistic=False, arrival_caps=caps)
    optimistic = _latest(
        transitions, all_nodes if unresolved_goals else goals, isolated, horizon_s, optimistic=True, arrival_caps=caps,
    )
    base = reference_time.replace(microsecond=0)
    subsecond = Fraction(reference_time.microsecond, 1_000_000)
    result = []
    for node in graph.nodes:
        supported = _whole_second(certain.get(node.node_id), subsecond)
        possible = _whole_second(optimistic.get(node.node_id), subsecond)
        if possible != supported:
            result.append(EvacuationDeadline(node.node_id, "insufficient_data", None))
        elif supported is None:
            result.append(EvacuationDeadline(node.node_id, "no_route", None))
        else:
            result.append(EvacuationDeadline(node.node_id, "deadline_known", base + timedelta(seconds=supported)))
    return tuple(result)
