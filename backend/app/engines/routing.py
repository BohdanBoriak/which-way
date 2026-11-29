"""Deterministic earliest-arrival paths under monotone Road Clock closures.

Every search runs for one travel mode. Driving uses ``travel_time_s`` on edges that allow driving; walking uses
``walking_time_s`` on edges that allow walking. Both modes read the same Road Clock exposures, apply the same burned
area restrictions and keep the same configured temporal margin before a predicted hazard: the margin is a buffer on
the hazard timing, not on the traveller, so it is not scaled for the slower mode. Walking durations are already
longer, so any deadline binds earlier for walkers.
"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from heapq import heappop, heappush
from math import fsum, isfinite
from typing import Literal

from app.engines.contracts import RoadClockEdge
from app.geodata.models import Position, RoadEdge, RoadNetwork
from app.geodata.osm import allows_driving, allows_walking


TravelMode = Literal["driving", "walking"]


@dataclass(frozen=True)
class RoutePath:
    destination_node: str
    edge_ids: tuple[str, ...]
    coordinates: tuple[Position, ...]
    duration_s: Fraction
    distance_m: float
    minimum_margin_s: Fraction | None


@dataclass(frozen=True)
class Transition:
    edge: RoadEdge
    travel_s: Fraction
    latest_exit_s: Fraction | None
    exposure: RoadClockEdge

    @property
    def unknown(self) -> bool:
        return self.exposure.availability_status == "unknown"

    @property
    def affected(self) -> bool:
        return self.exposure.availability_status == "already_affected"


def allows_mode(edge: RoadEdge, mode: TravelMode) -> bool:
    return allows_walking(edge) if mode == "walking" else allows_driving(edge)


def mode_time_s(edge: RoadEdge, mode: TravelMode) -> float | None:
    """Traversal time of the edge in the mode, or None when the mode may not use it."""
    if not allows_mode(edge, mode):
        return None
    return edge.walking_time_s if mode == "walking" else edge.travel_time_s


def supports_mode(graph: RoadNetwork, mode: TravelMode) -> bool:
    """Whether the prepared graph has any edge for the mode (bundles prepared before walking have none)."""
    return any(allows_mode(edge, mode) for edge in graph.edges)


def driving_transitions(
    graph: RoadNetwork, exposures: tuple[RoadClockEdge, ...], margin_s: float,
) -> tuple[Transition, ...] | None:
    return mode_transitions(graph, exposures, margin_s, "driving")


def mode_transitions(
    graph: RoadNetwork, exposures: tuple[RoadClockEdge, ...], margin_s: float, mode: TravelMode,
) -> tuple[Transition, ...] | None:
    """Use the same directed access, independent restrictions and exact deadlines for each search."""
    if not isfinite(margin_s) or margin_s < 0:
        return None
    clock = {item.edge_id: item for item in exposures}
    if len(clock) != len(exposures) or clock.keys() != {edge.edge_id for edge in graph.edges}:
        return None
    margin = Fraction(margin_s)
    transitions = []
    for edge in sorted(graph.edges, key=lambda item: item.edge_id):
        if not isfinite(edge.travel_time_s) or edge.travel_time_s <= 0:
            return None
        time_s = mode_time_s(edge, mode)
        if time_s is not None and (not isfinite(time_s) or time_s <= 0):
            return None
        exposure = clock[edge.edge_id]
        if exposure.burned_area_restricted or time_s is None:
            continue
        latest_exit_s = None
        if exposure.availability_status == "predicted_affected":
            lower = exposure.lower_bound_s
            if lower is None or not isfinite(lower) or lower < 0:
                return None
            latest_exit_s = Fraction(lower) - margin
        transitions.append(Transition(edge, Fraction(time_s), latest_exit_s, exposure))
    return tuple(transitions)


def outgoing_from(transitions: tuple[Transition, ...]) -> dict[str, list[Transition]]:
    outgoing: dict[str, list[Transition]] = defaultdict(list)
    for transition in transitions:
        outgoing[transition.edge.from_node_id].append(transition)
    return outgoing


def _search(
    outgoing: dict[str, list[Transition]], origin: str, goals: set[str], departure_s: Fraction,
    horizon_s: int | None, *, use_deadlines: bool = True, max_distance_m: float | None = None,
) -> tuple[str, Fraction, dict[str, str]] | None:
    """Earliest arrival at any goal. With max_distance_m, nodes whose earliest path is longer are not expanded."""
    queue = [(departure_s, origin)]
    earliest = {origin: departure_s}
    length = {origin: 0.0}
    previous: dict[str, str] = {}
    while queue:
        entry_s, node = heappop(queue)
        if entry_s != earliest[node]:
            continue
        if node in goals:
            return node, entry_s, previous
        for transition in outgoing.get(node, ()):
            exit_s = entry_s + transition.travel_s
            if horizon_s is not None and (transition.unknown or exit_s > horizon_s):
                continue
            if use_deadlines and transition.latest_exit_s is not None and exit_s >= transition.latest_exit_s:
                continue
            edge = transition.edge
            distance_m = length[node] + edge.length_m
            if max_distance_m is not None and distance_m > max_distance_m:
                continue
            current = earliest.get(edge.to_node_id)
            if current is None or exit_s < current:
                earliest[edge.to_node_id] = exit_s
                length[edge.to_node_id] = distance_m
                previous[edge.to_node_id] = edge.edge_id
                heappush(queue, (exit_s, edge.to_node_id))
    return None


def reconstruct(graph: RoadNetwork, previous: dict[str, str], origin: str, goal: str) -> tuple[RoadEdge, ...] | None:
    chain: list[RoadEdge] = []
    by_id = {edge.edge_id: edge for edge in graph.edges}
    node = goal
    while node != origin:
        edge = by_id.get(previous.get(node, ""))
        if edge is None or len(chain) == len(graph.nodes):
            return None
        chain.append(edge)
        node = edge.from_node_id
    return tuple(reversed(chain)) if chain else None


def _replay(
    graph: RoadNetwork, clock: dict[str, RoadClockEdge], previous: dict[str, str],
    origin: str, goal: str, departure_s: Fraction, expected_arrival_s: Fraction, horizon_s: int, margin_s: Fraction,
    mode: TravelMode,
) -> RoutePath | None:
    chain = reconstruct(graph, previous, origin, goal)
    if chain is None:
        return None

    positions = {item.node_id: item.position for item in graph.nodes}
    coordinates = [positions[origin]]
    node = origin
    exit_s = departure_s
    minimum_margin_s = None
    for edge in chain:
        exposure = clock[edge.edge_id]
        time_s = mode_time_s(edge, mode)
        if (
            edge.from_node_id != node or edge.coordinates[0] != coordinates[-1]
            or edge.coordinates[-1] != positions[edge.to_node_id] or time_s is None
            or exposure.burned_area_restricted or time_s <= 0
        ):
            return None
        exit_s += Fraction(time_s)
        if exit_s > horizon_s:
            return None
        if exposure.availability_status == "predicted_affected":
            if exposure.lower_bound_s is None:
                return None
            gap = Fraction(exposure.lower_bound_s) - exit_s
            if gap <= margin_s:
                return None
            minimum_margin_s = gap if minimum_margin_s is None else min(minimum_margin_s, gap)
        elif exposure.availability_status != "not_affected_within_horizon":
            return None
        coordinates.extend(edge.coordinates[1:])
        node = edge.to_node_id

    if node != goal or exit_s != expected_arrival_s:
        return None
    try:
        distance_m = fsum(edge.length_m for edge in chain)
    except OverflowError:
        return None
    return RoutePath(
        goal, tuple(edge.edge_id for edge in chain), tuple(coordinates), exit_s - departure_s,
        distance_m, minimum_margin_s,
    )


def earliest_route(
    graph: RoadNetwork, exposures: tuple[RoadClockEdge, ...], origin: str, goals: set[str],
    departure_s: Fraction, horizon_s: int, margin_s: float, mode: TravelMode = "driving",
    max_distance_m: float | None = None,
) -> RoutePath | Literal["no_route", "insufficient_data", "too_far"]:
    """Search the sealed Road Clock graph and recheck the chosen path in forward order.

    With max_distance_m (walking), only paths up to that length count. "insufficient_data" then means a goal lies
    within the length but beyond the horizon or coverage; "too_far" means goals are reachable only by longer paths.
    The cap prunes on the length of each node's earliest path, so it is exact when time is proportional to length
    and conservative otherwise.
    """
    if not 0 <= departure_s <= horizon_s or not goals or origin in goals:
        return "insufficient_data"
    transitions = mode_transitions(graph, exposures, margin_s, mode)
    if transitions is None:
        return "insufficient_data"
    outgoing = outgoing_from(tuple(transition for transition in transitions if not transition.affected))

    cap = {} if max_distance_m is None else {"max_distance_m": max_distance_m}
    result = _search(outgoing, origin, goals, departure_s, horizon_s, **cap)
    if result is not None:
        goal, arrival_s, previous = result
        clock = {item.edge_id: item for item in exposures}
        return _replay(graph, clock, previous, origin, goal, departure_s, arrival_s, horizon_s, Fraction(margin_s), mode) or "insufficient_data"

    # Relax only the sources of uncertainty. Known deadlines, restrictions and directions still apply.
    if _search(outgoing, origin, goals, departure_s, None, **cap) is not None:
        return "insufficient_data"
    if max_distance_m is not None and _search(outgoing, origin, goals, departure_s, None) is not None:
        return "too_far"
    return "no_route"


def baseline_path(
    graph: RoadNetwork, transitions: tuple[Transition, ...], origin: str, goal: str, departure_s: Fraction,
) -> tuple[RoadEdge, ...] | None:
    search = _search(outgoing_from(transitions), origin, {goal}, departure_s, None, use_deadlines=False)
    return reconstruct(graph, search[2], origin, goal) if search is not None else None
