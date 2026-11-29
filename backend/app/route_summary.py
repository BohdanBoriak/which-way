"""Route summary: road types along a found route and its distance from the fire.

"Fire" is the union of every published hazard_forecast frame polygon (all frames lie within the forecast horizon)
plus the scenario's active fire and thermal anomaly observations up to the forecast reference time. Distances are
metric, measured in the scenario's projected CRS. The union is built once per published forecast and cached.
"""

import json
import threading
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from math import fsum, isfinite
from pathlib import Path
from typing import Annotated, Literal

import numpy as np
import shapely
from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema
from pyproj import Transformer
from shapely.geometry import LineString, Point, shape
from shapely.geometry.base import BaseGeometry

from app.forecasts.repository import StoredRoadClock
from app.geodata.models import Position, RoadEdge
from app.geodata.osm import DEFAULT_SPEED_KPH

RoadType = Literal["paved_road", "unpaved_road", "path", "steps"]
PAVED_HIGHWAYS = frozenset(DEFAULT_SPEED_KPH)  # motorway ... living_street, service, unclassified and links
UNPAVED_HIGHWAYS = frozenset({"track"})
PATH_HIGHWAYS = frozenset({"path", "footway", "pedestrian", "cycleway", "bridleway"})
STEPS_HIGHWAYS = frozenset({"steps"})
FIRE_OBSERVATION_TYPES = frozenset({"active_fire", "thermal_anomaly"})
FIRE_CACHE_SIZE = 8

Distance = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class RouteRoadType(BaseModel, extra="forbid"):
    type: RoadType
    distance_m: Distance


class RouteSummary(BaseModel, extra="forbid"):
    road_types: tuple[RouteRoadType, ...]
    # None (omitted in responses) when the forecast has no hazard geometry and no fire observation.
    min_distance_to_fire_m: Distance | SkipJsonSchema[None] = None
    destination_distance_to_fire_m: Distance | SkipJsonSchema[None] = None


def road_type(edge: RoadEdge) -> RoadType:
    """Classify an edge by its OSM highway tag; untagged (synthetic) edges by whether cars may use them."""
    highway = edge.tags.get("highway")
    if highway in STEPS_HIGHWAYS:
        return "steps"
    if highway in UNPAVED_HIGHWAYS:
        return "unpaved_road"
    if highway in PATH_HIGHWAYS:
        return "path"
    if highway in PAVED_HIGHWAYS:
        return "paved_road"
    return "paved_road" if "driving" in edge.modes else "path"


def road_types(edges: Iterable[RoadEdge]) -> tuple[RouteRoadType, ...]:
    """Metres per road type over the edges, only types present, longest first (ties by type name)."""
    lengths: dict[RoadType, list[float]] = {}
    for edge in edges:
        lengths.setdefault(road_type(edge), []).append(edge.length_m)
    totals = {kind: round(fsum(values), 1) for kind, values in lengths.items()}
    return tuple(
        RouteRoadType(type=kind, distance_m=total)
        for kind, total in sorted(totals.items(), key=lambda item: (-item[1], item[0])) if total > 0
    )


@lru_cache(maxsize=8)
def _forward(metric_crs: str) -> Transformer:
    return Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True)


def _project(geometry: BaseGeometry, metric_crs: str) -> BaseGeometry:
    transformer = _forward(metric_crs)

    def forward(xy: np.ndarray) -> np.ndarray:
        x, y = transformer.transform(xy[:, 0], xy[:, 1])
        return np.column_stack((x, y))

    return shapely.transform(geometry, forward)


@dataclass(frozen=True)
class FireArea:
    """Fire geometry in the metric CRS, prepared for repeated distance queries."""

    metric_crs: str
    geometry: BaseGeometry

    def distance_m(self, coordinates: Sequence[Position]) -> float:
        """Metric distance from a point (one position) or a line (several) to the fire; 0 inside or crossing it."""
        local = _project(Point(coordinates[0]) if len(coordinates) == 1 else LineString(coordinates), self.metric_crs)
        if shapely.intersects(self.geometry, local):
            return 0.0
        return float(shapely.distance(self.geometry, local))


def fire_area(clock: StoredRoadClock, frames: Iterable[dict] = ()) -> FireArea | None:
    """Union of the hazard frame geometries (GeoJSON, WGS84) and the clock's fire observations, or None if empty."""
    parts = [shape(item) for item in frames]
    parts.extend(
        shape(item.geometry.model_dump(mode="json")) for item in clock.snapshot.inputs.observations
        if item.observation_type in FIRE_OBSERVATION_TYPES and item.observed_at <= clock.reference_time
    )
    parts = [item for item in parts if not item.is_empty]
    if not parts:
        return None
    metric_crs = clock.snapshot.inputs.metric_crs
    union = shapely.union_all([shapely.make_valid(_project(item, metric_crs)) for item in parts])
    if union.is_empty:
        return None
    shapely.prepare(union)
    return FireArea(metric_crs, union)


_observation_fires: OrderedDict[str, tuple[object, FireArea | None]] = OrderedDict()
_observation_lock = threading.Lock()


def observation_fire(clock: StoredRoadClock) -> FireArea | None:
    """Fire from the clock's observations only (no published frames available), cached per verified snapshot."""
    with _observation_lock:
        cached = _observation_fires.get(clock.forecast_id)
        if cached is not None and cached[0] is clock.snapshot:
            _observation_fires.move_to_end(clock.forecast_id)
            return cached[1]
    fire = fire_area(clock)
    with _observation_lock:
        _observation_fires[clock.forecast_id] = (clock.snapshot, fire)
        _observation_fires.move_to_end(clock.forecast_id)
        while len(_observation_fires) > FIRE_CACHE_SIZE:
            _observation_fires.popitem(last=False)
    return fire


class FireIndex:
    """Fire areas of published forecasts, read from their hazard_forecast layer and cached per forecast.

    Published forecast directories are immutable (a forecast ID is never reused) and the caller has already verified
    the publication receipt, so the cache key is the forecast ID plus the hazard file's size and modification time.
    """

    def __init__(self, artifacts: Path) -> None:
        self.artifacts = artifacts
        self._cache: OrderedDict[tuple, FireArea | None] = OrderedDict()
        self._lock = threading.Lock()

    def _hazard_file(self, forecast_id: str) -> Path | None:
        folder = self.artifacts / "forecasts" / forecast_id
        manifest = json.loads((folder / "manifest.json").read_bytes())
        layer = next((item for item in manifest.get("layers", ()) if item.get("role") == "hazard_forecast"), None)
        return None if layer is None else folder / Path(layer["url"]).name

    def fire(self, clock: StoredRoadClock | None) -> FireArea | None:
        if clock is None:
            return None
        try:
            path = self._hazard_file(clock.forecast_id)
            stat = path.stat() if path is not None else None
        except (OSError, ValueError, KeyError, TypeError):
            return observation_fire(clock)
        key = (clock.forecast_id, None if stat is None else (stat.st_size, stat.st_mtime_ns))
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        frames: list[dict] = []
        if path is not None:
            try:
                data = json.loads(path.read_bytes())
                frames = [item["geometry"] for item in data["features"] if item.get("geometry")]
            except (OSError, ValueError, KeyError, TypeError):
                return observation_fire(clock)
        fire = fire_area(clock, frames)
        with self._lock:
            self._cache[key] = fire
            while len(self._cache) > FIRE_CACHE_SIZE:
                self._cache.popitem(last=False)
        return fire


def _rounded(value: float) -> float | None:
    return round(value, 1) if isfinite(value) else None


def summarize_route(
    clock: StoredRoadClock, edge_ids: Sequence[str], coordinates: Sequence[Position], destination: Position,
    fire: FireArea | None,
) -> RouteSummary:
    """Road types over the route edges (they sum to the route distance_m) and distances to the fire."""
    by_id = _edges_by_id(clock)
    summary = RouteSummary(road_types=road_types(by_id[edge_id] for edge_id in edge_ids))
    if fire is None:
        return summary
    return summary.model_copy(update={
        "min_distance_to_fire_m": _rounded(fire.distance_m(coordinates)),
        "destination_distance_to_fire_m": _rounded(fire.distance_m((destination,))),
    })


_edge_maps: OrderedDict[int, tuple[object, dict[str, RoadEdge]]] = OrderedDict()
_edge_lock = threading.Lock()


def _edges_by_id(clock: StoredRoadClock) -> dict[str, RoadEdge]:
    graph = clock.graph
    with _edge_lock:
        cached = _edge_maps.get(id(graph))
        if cached is not None and cached[0] is graph:
            return cached[1]
    mapping = {edge.edge_id: edge for edge in graph.edges}
    with _edge_lock:
        _edge_maps[id(graph)] = (graph, mapping)
        while len(_edge_maps) > FIRE_CACHE_SIZE:
            _edge_maps.popitem(last=False)
    return mapping
