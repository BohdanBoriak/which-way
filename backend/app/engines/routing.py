"""Deterministic earliest-arrival paths under monotone Road Clock closures."""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from heapq import heappop, heappush
from math import fsum, isfinite
from typing import Literal

from app.engines.contracts import RoadClockEdge
from app.geodata.models import Position, RoadEdge, RoadNetwork
from app.geodata.osm import allows_driving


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
    unknown: bool


def _search(
    outgoing: dict[str, list[Transition]], origin: str, goals: set[str], departure_s: Fraction,
    horizon_s: int | None,
) -> tuple[str, Fraction, dict[str, str]] | None:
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
            if horizon_s is not None and (transition.unknown or exit_s > horizon_s):
                continue
            if transition.latest_exit_s is not None and exit_s >= transition.latest_exit_s:
                continue
            edge = transition.edge
            current = earliest.get(edge.to_node_id)
            if current is None or exit_s < current:
                earliest[edge.to_node_id] = exit_s
                previous[edge.to_node_id] = edge.edge_id
                heappush(queue, (exit_s, edge.to_node_id))
    return None


def _replay(
    graph: RoadNetwork, clock: dict[str, RoadClockEdge], previous: dict[str, str],
    origin: str, goal: str, departure_s: Fraction, expected_arrival_s: Fraction, horizon_s: int, margin_s: Fraction,
) -> RoutePath | None:
    chain: list[RoadEdge] = []
    by_id = {edge.edge_id: edge for edge in graph.edges}
    node = goal
    while node != origin:
        edge = by_id.get(previous.get(node, ""))
        if edge is None or len(chain) == len(graph.nodes):
            return None
        chain.append(edge)
        node = edge.from_node_id
    if not chain:
        return None
    chain.reverse()

    positions = {item.node_id: item.position for item in graph.nodes}
    coordinates = [positions[origin]]
    exit_s = departure_s
    minimum_margin_s = None
    for edge in chain:
        exposure = clock[edge.edge_id]
        if (
            edge.from_node_id != node or edge.coordinates[0] != coordinates[-1]
            or edge.coordinates[-1] != positions[edge.to_node_id] or not allows_driving(edge)
            or exposure.burned_area_restricted or edge.travel_time_s <= 0
        ):
            return None
        exit_s += Fraction(edge.travel_time_s)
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
    departure_s: Fraction, horizon_s: int, margin_s: float,
) -> RoutePath | Literal["no_route", "insufficient_data"]:
    """Search the sealed Road Clock graph and recheck the chosen path in forward order."""
    if not 0 <= departure_s <= horizon_s or not goals or origin in goals or not isfinite(margin_s) or margin_s < 0:
        return "insufficient_data"
    clock = {item.edge_id: item for item in exposures}
    if len(clock) != len(exposures) or clock.keys() != {edge.edge_id for edge in graph.edges}:
        return "insufficient_data"

    margin = Fraction(margin_s)
    outgoing: dict[str, list[Transition]] = defaultdict(list)
    for edge in sorted(graph.edges, key=lambda item: item.edge_id):
        if not isfinite(edge.travel_time_s) or edge.travel_time_s <= 0:
            return "insufficient_data"
        exposure = clock[edge.edge_id]
        if exposure.burned_area_restricted or exposure.availability_status == "already_affected" or not allows_driving(edge):
            continue
        latest_exit_s = None
        if exposure.availability_status == "predicted_affected":
            if exposure.lower_bound_s is None or not isfinite(exposure.lower_bound_s) or exposure.lower_bound_s < 0:
                return "insufficient_data"
            latest_exit_s = Fraction(exposure.lower_bound_s) - margin
        outgoing[edge.from_node_id].append(Transition(
            edge, Fraction(edge.travel_time_s), latest_exit_s, exposure.availability_status == "unknown",
        ))

    result = _search(outgoing, origin, goals, departure_s, horizon_s)
    if result is not None:
        goal, arrival_s, previous = result
        return _replay(graph, clock, previous, origin, goal, departure_s, arrival_s, horizon_s, margin) or "insufficient_data"

    # Relax only the sources of uncertainty. Known deadlines, restrictions and directions still apply.
    if _search(outgoing, origin, goals, departure_s, None) is not None:
        return "insufficient_data"
    return "no_route"
