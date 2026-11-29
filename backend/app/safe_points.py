"""Walking safe points: walkable graph nodes outside the modeled fire, used as walking destinations.

"Fire" is the union of every published hazard_forecast frame up to the horizon plus the scenario's fire
observations (active fire, thermal anomaly, and the selected synthetic ignition of the demonstration). A safe point
is a node with a walkable outgoing edge that is classified ``safe_within_horizon`` (every road edge within
SAFETY_RADIUS_M is modeled as not affected within the horizon) and lies at least the configured distance from the
fire. Safe points are virtual: they are not added to the scenario evacuation points or to the manifest.
"""

import json
import threading
from collections import OrderedDict
from dataclasses import dataclass
from math import floor
from pathlib import Path
from typing import Literal

import numpy as np
import shapely
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema
from pyproj import Transformer
from shapely.geometry import shape

from app.engines.destination_safety import SAFETY_RADIUS_M, _near
from app.forecasts.models import experiment_observations
from app.forecasts.repository import StoredRoadClock
from app.geodata.osm import allows_walking
from app.scenarios import Destination

FIRE_OBSERVATION_TYPES = frozenset({"active_fire", "thermal_anomaly", "synthetic_ignition"})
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


@dataclass(frozen=True)
class FireExtent:
    """The fire in the forecast's metric CRS, with the transformer from WGS84 longitude/latitude."""

    forecast_id: str
    geometry: shapely.Geometry
    transformer: Transformer

    def distances_m(self, positions: list[tuple[float, float]] | np.ndarray) -> np.ndarray:
        array = np.asarray(positions, dtype=float).reshape(-1, 2)
        x, y = self.transformer.transform(array[:, 0], array[:, 1])
        return shapely.distance(shapely.points(np.column_stack((x, y))), self.geometry)

    def distance_m(self, position: tuple[float, float]) -> float:
        return float(self.distances_m([position])[0])

    def line_distance_m(self, coordinates: tuple[tuple[float, float], ...]) -> float:
        array = np.asarray(coordinates, dtype=float).reshape(-1, 2)
        x, y = self.transformer.transform(array[:, 0], array[:, 1])
        geometry = shapely.points((x[0], y[0])) if len(x) == 1 else shapely.linestrings(np.column_stack((x, y)))
        return float(shapely.distance(geometry, self.geometry))


_fire_cache: OrderedDict[tuple[str, str], FireExtent | None] = OrderedDict()
_safe_cache: OrderedDict[tuple, dict[str, float]] = OrderedDict()
_lock = threading.Lock()


def _remember(cache: OrderedDict, key, value):
    with _lock:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _CACHE_SIZE:
            cache.popitem(last=False)
    return value


def _cached(cache: OrderedDict, key):
    with _lock:
        if key in cache:
            cache.move_to_end(key)
            return True, cache[key]
    return False, None


def _hazard_frames(artifacts: Path, clock: StoredRoadClock) -> list[shapely.Geometry]:
    folder = artifacts / "forecasts" / clock.forecast_id
    try:
        manifest = json.loads((folder / "manifest.json").read_bytes())
        layer = next((item for item in manifest["layers"] if item["role"] == "hazard_forecast"), None)
        if layer is None:
            return []
        collection = json.loads((folder / Path(layer["url"]).name).read_bytes())
    except (OSError, ValueError, KeyError, TypeError):
        return []
    frames = []
    for feature in collection.get("features", ()):
        offset = (feature.get("properties") or {}).get("offset_s")
        if offset is None or offset > clock.horizon_s or not feature.get("geometry"):
            continue
        frames.append(shape(feature["geometry"]))
    return frames


def fire_extent(artifacts: Path | None, clock: StoredRoadClock) -> FireExtent | None:
    """Fire geometry for a pinned forecast, or None when it has neither hazard frames nor fire observations.

    Cached per forecast: a published forecast and its sealed snapshot never change.
    """
    key = (clock.forecast_id, str(artifacts))
    hit, value = _cached(_fire_cache, key)
    if hit:
        return value
    snapshot = clock.snapshot
    parts = _hazard_frames(artifacts, clock) if artifacts is not None else []
    parts += [
        shape(item.geometry.model_dump(mode="json"))
        for item in experiment_observations(snapshot.inputs.observations, snapshot.initial)
        if item.observation_type in FIRE_OBSERVATION_TYPES and item.observed_at <= clock.reference_time
    ]
    extent = None
    if parts:
        transformer = Transformer.from_crs("EPSG:4326", snapshot.inputs.metric_crs, always_xy=True)
        geometry = shapely.transform(shapely.union_all(parts), lambda xy: np.column_stack(
            transformer.transform(xy[:, 0], xy[:, 1]),
        ))
        shapely.prepare(geometry)
        extent = FireExtent(clock.forecast_id, geometry, transformer)
    return _remember(_fire_cache, key, extent)


def safe_points(clock: StoredRoadClock, fire: FireExtent, min_fire_m: float) -> dict[str, float]:
    """Safe walking nodes of the pinned graph mapped to their distance from the fire in metres.

    Bulk version of destination_safety.classify_destinations restricted to its safe outcome: only edges that are
    not modeled as clear (affected, predicted affected, restricted, unknown or missing) can disqualify a node, so
    only those enter a metric STRtree; candidate pairs are then confirmed with the same local-metre check.
    """
    key = (clock.forecast_id, fire.forecast_id, id(fire), float(min_fire_m))
    hit, value = _cached(_safe_cache, key)
    if hit:
        return value
    graph = clock.graph
    walkable = {edge.from_node_id for edge in graph.edges if allows_walking(edge)}
    nodes = [node for node in sorted(graph.nodes, key=lambda item: item.node_id) if node.node_id in walkable]
    if not nodes:
        return _remember(_safe_cache, key, {})
    positions = np.asarray([node.position for node in nodes], dtype=float)
    distances = fire.distances_m(positions)
    keep = np.flatnonzero(distances >= min_fire_m)
    exposures = {item.edge_id: item for item in clock.edges}
    bad = [
        edge for edge in graph.edges
        if (exposure := exposures.get(edge.edge_id)) is None or exposure.burned_area_restricted
        or exposure.availability_status != "not_affected_within_horizon"
    ]
    disqualified: set[int] = set()
    if bad and len(keep):
        transform = fire.transformer.transform
        lines = []
        for edge in bad:
            coordinates = np.asarray(edge.coordinates, dtype=float)
            x, y = transform(coordinates[:, 0], coordinates[:, 1])
            lines.append(
                shapely.points((x[0], y[0])) if len(x) == 1 else shapely.linestrings(np.column_stack((x, y)))
            )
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
    result = {
        nodes[index].node_id: float(distances[index]) for index in keep.tolist() if index not in disqualified
    }
    return _remember(_safe_cache, key, result)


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
