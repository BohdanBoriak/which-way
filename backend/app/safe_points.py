"""Walking safe points: walkable graph nodes outside the modeled fire, used as walking destinations.

"Fire" is app.route_summary.FireArea (the union of the published hazard_forecast frames plus active fire and thermal
anomaly observations), so the safe-point distance and route_summary measure against the same fire. A safe point is a
node with a walkable outgoing edge that is classified ``safe_within_horizon`` (every road edge within SAFETY_RADIUS_M
is modeled as not affected within the horizon) and lies at least the configured distance from the fire. Safe points
are virtual: they are not added to the scenario evacuation points or to the manifest.
"""

import threading
from collections import OrderedDict
from dataclasses import dataclass
from math import floor
from typing import Literal

import numpy as np
import shapely
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from app.engines.destination_safety import SAFETY_RADIUS_M, _near
from app.forecasts.repository import StoredRoadClock
from app.geodata.osm import allows_walking
from app.route_summary import FireArea, _forward
from app.scenarios import Destination

SAFE_POINT_PREFIX = "safe_point_"
# Metric prefilter slack over the exact local-metre safety check (projection differences are far smaller).
_PREFILTER_SLACK_M = 50.0
_CACHE_SIZE = 8


class RouteDestination(Destination):
    """A route destination: a published named place (kind absent) or a virtual walking safe point."""

    kind: Literal["named_place", "safe_point"] | SkipJsonSchema[None] = Field(
        default=None, description="Absent means named_place.",
    )


@dataclass(frozen=True)
class WalkingRules:
    max_m: float = 5000.0
    min_fire_m: float = 1000.0


def fire_distances_m(fire: FireArea, positions) -> np.ndarray:
    """Vectorised FireArea.distance_m for many WGS84 positions (0 inside the fire)."""
    array = np.asarray(positions, dtype=float).reshape(-1, 2)
    x, y = _forward(fire.metric_crs).transform(array[:, 0], array[:, 1])
    return shapely.distance(shapely.points(np.column_stack((x, y))), fire.geometry)


_safe_cache: OrderedDict[tuple, tuple[object, dict[str, float]]] = OrderedDict()
_lock = threading.Lock()


def safe_points(clock: StoredRoadClock, fire: FireArea, min_fire_m: float) -> dict[str, float]:
    """Safe walking nodes of the pinned graph mapped to their distance from the fire in metres.

    Bulk version of destination_safety.classify_destinations restricted to its safe outcome: only edges that are
    not modeled as clear (affected, predicted affected, restricted, unknown or missing) can disqualify a node, so
    only those enter a metric STRtree; candidate pairs are then confirmed with the same local-metre check.
    Cached per forecast, fire geometry and minimum distance.
    """
    key = (clock.forecast_id, id(fire.geometry), float(min_fire_m))
    with _lock:
        cached = _safe_cache.get(key)
        if cached is not None and cached[0] is fire.geometry:
            _safe_cache.move_to_end(key)
            return cached[1]
    result = _classify(clock, fire, min_fire_m)
    with _lock:
        _safe_cache[key] = (fire.geometry, result)
        _safe_cache.move_to_end(key)
        while len(_safe_cache) > _CACHE_SIZE:
            _safe_cache.popitem(last=False)
    return result


def _classify(clock: StoredRoadClock, fire: FireArea, min_fire_m: float) -> dict[str, float]:
    graph = clock.graph
    walkable = {edge.from_node_id for edge in graph.edges if allows_walking(edge)}
    nodes = [node for node in sorted(graph.nodes, key=lambda item: item.node_id) if node.node_id in walkable]
    if not nodes:
        return {}
    positions = np.asarray([node.position for node in nodes], dtype=float)
    distances = fire_distances_m(fire, positions)
    keep = np.flatnonzero(distances >= min_fire_m)
    exposures = {item.edge_id: item for item in clock.edges}
    bad = [
        edge for edge in graph.edges
        if (exposure := exposures.get(edge.edge_id)) is None or exposure.burned_area_restricted
        or exposure.availability_status != "not_affected_within_horizon"
    ]
    disqualified: set[int] = set()
    if bad and len(keep):
        transform = _forward(fire.metric_crs).transform
        lines = []
        for edge in bad:
            coordinates = np.asarray(edge.coordinates, dtype=float)
            x, y = transform(coordinates[:, 0], coordinates[:, 1])
            lines.append(shapely.linestrings(np.column_stack((x, y))))
        tree = shapely.STRtree(lines)
        x, y = transform(positions[keep, 0], positions[keep, 1])
        point_index, edge_index = tree.query(
            shapely.points(np.column_stack((x, y))), predicate="dwithin", distance=SAFETY_RADIUS_M + _PREFILTER_SLACK_M,
        )
        for local, edge_at in zip(point_index.tolist(), edge_index.tolist()):
            index = int(keep[local])
            if index in disqualified:
                continue
            node, edge = nodes[index], bad[edge_at]
            if node.node_id in (edge.from_node_id, edge.to_node_id) or _near(edge.coordinates, node.position, SAFETY_RADIUS_M):
                disqualified.add(index)
    return {nodes[index].node_id: float(distances[index]) for index in keep.tolist() if index not in disqualified}


def safe_point_destination(clock: StoredRoadClock, node_id: str, fire_m: float) -> RouteDestination:
    synthetic = clock.snapshot.inputs.scenario_type == "synthetic"
    position = next(node.position for node in clock.graph.nodes if node.node_id == node_id)
    km = floor(fire_m / 100) / 10  # rounded down: never states a larger distance than computed
    return RouteDestination(
        destination_id=SAFE_POINT_PREFIX + node_id, name=f"Safe point · {km:.1f} km from the fire",
        position={"type": "Point", "coordinates": position}, source=clock.graph.source_id,
        provenance="synthetic" if synthetic else "observed",
        verification_status="demonstration" if synthetic else "unverified", kind="safe_point",
    )
