"""Attach a route origin that is not a graph node to the nearest road node usable by the travel mode.

The access leg from the chosen point to the attached node is not part of the road graph, so the
Road Clock does not evaluate it against the hazard. Callers must report the attachment distance.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import hypot, isfinite

from pyproj import Transformer
from pyproj.exceptions import ProjError

from app.engines.contracts import RoadClockEdge
from app.geodata.models import Position, RoadNetwork
from app.engines.routing import TravelMode, allows_mode


@dataclass(frozen=True)
class OriginAttachment:
    node_id: str
    distance_m: float


@lru_cache(maxsize=8)
def _forward(metric_crs: str) -> Transformer:
    return Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True)


def _project(transformer: Transformer, position: Position) -> tuple[float, float] | None:
    try:
        x, y = transformer.transform(position[0], position[1], errcheck=True)
    except ProjError:
        return None
    return (x, y) if isfinite(x) and isfinite(y) else None


def _clear_at_departure(exposure: RoadClockEdge, departure_s: Fraction) -> bool:
    if exposure.burned_area_restricted:
        return False
    if exposure.availability_status == "not_affected_within_horizon":
        return True
    if exposure.availability_status == "predicted_affected" and exposure.lower_bound_s is not None:
        return Fraction(exposure.lower_bound_s) > departure_s
    return False


def attach_origin(
    graph: RoadNetwork, exposures: tuple[RoadClockEdge, ...], metric_crs: str, position: Position,
    departure_s: Fraction, max_distance_m: float, mode: TravelMode = "driving",
) -> OriginAttachment | None:
    """Return the nearest unique-position node with an outgoing edge usable by the mode within the distance.

    Nodes with an outgoing edge that is not affected by the hazard at departure (nor burned-restricted)
    are preferred over nearer nodes whose every outgoing edge is affected. A start in the fire area
    therefore still attaches, and the Road Clock search reports the hazard outcome instead of a
    misleading "outside the road network". Distances compare at millimetre
    resolution, so projection rounding noise cannot decide; remaining ties break on the node ID.
    """
    if not isfinite(max_distance_m) or max_distance_m <= 0:
        return None
    clock = {item.edge_id: item for item in exposures}
    usable: dict[str, bool] = {}
    for edge in graph.edges:
        exposure = clock.get(edge.edge_id)
        if exposure is None or not allows_mode(edge, mode):
            continue
        clear = _clear_at_departure(exposure, departure_s)
        usable[edge.from_node_id] = usable.get(edge.from_node_id, False) or clear
    if not usable:
        return None
    try:
        transformer = _forward(metric_crs)
    except ProjError:
        return None
    start = _project(transformer, position)
    if start is None:
        return None
    seen: dict[Position, int] = {}
    for node in graph.nodes:
        seen[node.position] = seen.get(node.position, 0) + 1
    best: tuple[bool, float, str] | None = None
    for node in graph.nodes:
        if node.node_id not in usable or seen[node.position] != 1:
            continue
        point = _project(transformer, node.position)
        if point is None:
            continue
        distance = hypot(point[0] - start[0], point[1] - start[1])
        if distance > max_distance_m:
            continue
        key = (not usable[node.node_id], round(distance, 3), node.node_id)
        if best is None or key < best:
            best = key
    return OriginAttachment(best[2], best[1]) if best is not None else None
