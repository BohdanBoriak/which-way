"""Conservative exposure of each destination to the modeled hazard, read from the sealed Road Clock.

The continuous arrival field is not persisted with a forecast; the sealed Road Clock is. A destination is judged by
every road edge whose geometry passes within SAFETY_RADIUS_M of it (always including the edges at its node). The
Road Clock already widens each edge by its exposure buffer, so the check covers the place and its approaches:

- ``at_risk``: some nearby edge is already affected or predicted affected; ``hazard_s`` is the earliest lower bound.
- ``unknown``: no nearby edge is at risk, but some nearby edge (or the destination itself) lies outside coverage.
- ``safe_within_horizon``: every nearby edge is modeled as not affected within the forecast horizon.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import cos, hypot, isfinite, radians
from typing import Literal

from app.engines.contracts import RoadClockEdge
from app.geodata.models import Position, RoadNetwork

SAFETY_RADIUS_M = 500.0
# A fallback destination must stay clear of the modeled hazard at least this long after the estimated arrival.
FALLBACK_CLEARANCE_S = 3600.0

SafetyStatus = Literal["safe_within_horizon", "at_risk", "unknown"]


@dataclass(frozen=True)
class DestinationSafety:
    status: SafetyStatus
    hazard_s: float | None = None  # Earliest modeled hazard arrival (offset from the reference time) when at risk.


def _local_metres(origin: Position, point: Position) -> tuple[float, float]:
    lat = radians(origin[1])
    return (point[0] - origin[0]) * 111_320.0 * cos(lat), (point[1] - origin[1]) * 110_574.0


def _segment_distance_m(origin: Position, a: Position, b: Position) -> float:
    ax, ay = _local_metres(origin, a)
    bx, by = _local_metres(origin, b)
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length2))
    return hypot(ax + t * dx, ay + t * dy)


def _near(edge_coordinates: tuple[Position, ...], position: Position, radius_m: float) -> bool:
    if len(edge_coordinates) == 1:
        return hypot(*_local_metres(position, edge_coordinates[0])) <= radius_m
    return any(
        _segment_distance_m(position, a, b) <= radius_m for a, b in zip(edge_coordinates, edge_coordinates[1:])
    )


def classify_destinations(
    graph: RoadNetwork, exposures: Iterable[RoadClockEdge], nodes: Iterable[str], radius_m: float = SAFETY_RADIUS_M,
) -> dict[str, DestinationSafety]:
    """Classify destination nodes of graph against the Road Clock. Deterministic and order-independent."""
    clock = {item.edge_id: item for item in exposures}
    positions = {node.node_id: node.position for node in graph.nodes}
    result: dict[str, DestinationSafety] = {}
    for node in sorted(set(nodes)):
        position = positions.get(node)
        if position is None:
            result[node] = DestinationSafety("unknown")
            continue
        hazard: float | None = None
        unknown = False
        seen = False
        for edge in graph.edges:
            if node not in (edge.from_node_id, edge.to_node_id) and not _near(edge.coordinates, position, radius_m):
                continue
            exposure = clock.get(edge.edge_id)
            seen = True
            if exposure is None or exposure.availability_status == "unknown":
                unknown = True
                continue
            if exposure.availability_status == "already_affected" or exposure.burned_area_restricted:
                hazard = 0.0
            elif exposure.availability_status == "predicted_affected":
                lower = exposure.lower_bound_s
                if lower is None or not isfinite(lower):
                    unknown = True
                    continue
                lower = max(0.0, float(lower))
                hazard = lower if hazard is None else min(hazard, lower)
        if hazard is not None:
            result[node] = DestinationSafety("at_risk", hazard)
        elif unknown or not seen:
            result[node] = DestinationSafety("unknown")
        else:
            result[node] = DestinationSafety("safe_within_horizon")
    return result


def fallback_allowed(
    safety: DestinationSafety, arrival_s: float, margin_s: float = 0.0, clearance_s: float = FALLBACK_CLEARANCE_S,
) -> bool:
    """An at-risk destination is usable only if the modeled hazard arrives clearance_s (and margin_s) after arrival.

    Routing prefers clearance_s = FALLBACK_CLEARANCE_S; as a last resort (and for evacuation deadlines) it accepts
    clearance_s = 0, i.e. arrival at least the configured margin before the modeled hazard, never less.
    """
    if safety.status != "at_risk":
        return True
    assert safety.hazard_s is not None
    return safety.hazard_s >= arrival_s + max(clearance_s, margin_s)


def hazard_clock(reference_time: datetime, hazard_s: float) -> str:
    """HH:MM UTC, rounded down so the warning never states a later time than modeled."""
    moment = reference_time + timedelta(seconds=int(hazard_s))
    return moment.strftime("%H:%M UTC")


# Live detections seed the forecast as points at the reference time, so the modeled hazard right next to a detection
# can be understated (sensor footprint, growth since acquisition). Routes this close to one carry a warning.
DETECTION_STANDOFF_M = 1000.0


def _vertices(geometry) -> list[Position]:
    if geometry.type == "Point":
        return [tuple(geometry.coordinates)]
    polygons = (geometry.coordinates,) if geometry.type == "Polygon" else geometry.coordinates
    return [tuple(point) for polygon in polygons for ring in polygon for point in ring]


def nearest_detection_m(path: tuple[Position, ...], detections: Iterable) -> float | None:
    """Smallest distance in metres from a path (a point or a polyline) to the vertices of detection geometries."""
    points = [point for item in detections for point in _vertices(item)]
    if not points or not path:
        return None
    if len(path) == 1:
        return min(hypot(*_local_metres(point, path[0])) for point in points)
    return min(_segment_distance_m(point, a, b) for point in points for a, b in zip(path, path[1:]))
