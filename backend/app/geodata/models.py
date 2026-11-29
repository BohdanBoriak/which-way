from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator, AwareDatetime, BaseModel, Field, StringConstraints, WithJsonSchema, field_serializer, model_validator,
)


EntityId = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_-]+$")]
Text = Annotated[str, StringConstraints(min_length=1)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Position = tuple[Longitude, Latitude]
ScenarioType = Literal["synthetic", "historical", "current"]
TravelMode = Literal["driving", "walking"]


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcTime = Annotated[
    AwareDatetime,
    AfterValidator(_utc),
    WithJsonSchema({"type": "string", "format": "date-time", "pattern": "Z$"}, mode="serialization"),
]


def _ordered(bounds: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    west, south, east, north = bounds
    if not (west < east and south < north):
        raise ValueError("Bounds must have positive extent and must not cross the antimeridian")
    return bounds


Bounds = Annotated[tuple[Longitude, Latitude, Longitude, Latitude], AfterValidator(_ordered)]


def contains(bounds: Bounds, position: Position) -> bool:
    west, south, east, north = bounds
    lon, lat = position
    return west <= lon <= east and south <= lat <= north


class Point(BaseModel, extra="forbid"):
    type: Literal["Point"]
    coordinates: Position


def _closed_ring(ring: tuple[Position, ...]) -> tuple[Position, ...]:
    if ring[0] != ring[-1] or len(set(ring[:-1])) < 3:
        raise ValueError("Polygon rings must be closed with at least three distinct vertices")
    return ring


Ring = Annotated[tuple[Position, ...], Field(min_length=4), AfterValidator(_closed_ring)]
PolygonCoordinates = Annotated[tuple[Ring, ...], Field(min_length=1)]


class Polygon(BaseModel):
    type: Literal["Polygon"]
    coordinates: PolygonCoordinates


class MultiPolygon(BaseModel):
    type: Literal["MultiPolygon"]
    coordinates: Annotated[tuple[PolygonCoordinates, ...], Field(min_length=1)]


ObservationGeometry = Annotated[Point | Polygon | MultiPolygon, Field(discriminator="type")]


class SourceIdentity(BaseModel):
    source_id: EntityId
    name: Text
    dataset_reference: Text


class SourceSummary(SourceIdentity):
    provenance: Literal["observed", "synthetic"]


class SourceMetadata(SourceIdentity):
    provenance: Literal["observed", "modeled", "synthetic"]
    observed_at: UtcTime | None = None
    available_at: UtcTime | None = None
    downloaded_at: UtcTime | None = None
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None
    source_url: str | None = None
    availability_evidence: str | None = None
    coverage: Bounds
    crs: str | None = None
    attribution: Text
    limitations: tuple[str, ...] = ()

    def available_by(self, cutoff: datetime) -> bool:
        return (
            self.observed_at is not None
            and self.available_at is not None
            and self.observed_at <= self.available_at <= cutoff
            and (self.provenance == "synthetic" or bool(self.availability_evidence))
        )


class ObservationOption(BaseModel):
    observation_id: EntityId
    source_id: EntityId
    observed_at: UtcTime
    received_at: UtcTime


class Observation(BaseModel):
    observation_id: EntityId
    source_id: EntityId
    observed_at: UtcTime
    received_at: UtcTime | None = None
    observation_type: Literal["thermal_anomaly", "active_fire", "burned_area", "synthetic_ignition"]
    provenance: Literal["observed", "synthetic"]
    geometry: ObservationGeometry

    @model_validator(mode="after")
    def check_provenance(self) -> "Observation":
        if (self.observation_type == "synthetic_ignition") != (self.provenance == "synthetic"):
            raise ValueError("Synthetic ignitions must have synthetic provenance")
        if self.received_at is not None and self.received_at < self.observed_at:
            raise ValueError("Observation availability cannot precede acquisition")
        return self

    def positions(self) -> tuple[Position, ...]:
        if isinstance(self.geometry, Point):
            return (self.geometry.coordinates,)
        polygons = (self.geometry.coordinates,) if isinstance(self.geometry, Polygon) else self.geometry.coordinates
        return tuple(position for polygon in polygons for ring in polygon for position in ring)


class Wind(BaseModel):
    source_id: EntityId
    valid_at: UtcTime
    wind_speed_m_s: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    wind_from_deg: Annotated[float, Field(ge=0, lt=360)]


class RoadNode(BaseModel):
    node_id: EntityId
    position: Position


class RoadEdge(BaseModel):
    edge_id: EntityId
    from_node_id: EntityId
    to_node_id: EntityId
    coordinates: Annotated[tuple[Position, ...], Field(min_length=2)]
    length_m: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    speed_m_s: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    travel_time_s: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    speed_basis: Literal["osm_maxspeed", "road_class_assumption", "synthetic"]
    osm_way_id: int | None = None
    tags: dict[str, str] = Field(default_factory=dict)
    # Travel modes this directed edge carries. The default keeps older bundles and fixtures car-only. For a
    # walking-only edge speed_m_s and travel_time_s repeat the walking values (they are not car durations).
    modes: Annotated[frozenset[TravelMode], Field(min_length=1)] = frozenset({"driving"})
    walking_time_s: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None

    @field_serializer("modes")
    def _sorted_modes(self, modes: frozenset[TravelMode]) -> list[str]:
        return sorted(modes)

    @model_validator(mode="after")
    def check_modes(self) -> "RoadEdge":
        if "walking" in self.modes and self.walking_time_s is None:
            raise ValueError("walking_time_s is required when the edge carries the walking mode")
        return self


class RoadNetwork(BaseModel):
    source_id: EntityId
    nodes: Annotated[tuple[RoadNode, ...], Field(min_length=1)]
    edges: Annotated[tuple[RoadEdge, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def check_topology(self) -> "RoadNetwork":
        node_positions = {node.node_id: node.position for node in self.nodes}
        if len(node_positions) != len(self.nodes) or len({edge.edge_id for edge in self.edges}) != len(self.edges):
            raise ValueError("Road node and edge IDs must be unique")
        for edge in self.edges:
            if (
                node_positions.get(edge.from_node_id) != edge.coordinates[0]
                or node_positions.get(edge.to_node_id) != edge.coordinates[-1]
                or edge.from_node_id == edge.to_node_id
            ):
                raise ValueError("Road edge endpoints must match distinct nodes")
        return self


class SpatialLayer(BaseModel):
    source_id: EntityId
    path: Path
    crs: Text
    format: Literal["geotiff", "geojson"]


class SpreadRateAssumption(BaseModel, extra="forbid"):
    """Scenario-level directional spread rates for non-synthetic experiments, stated as an assumption."""

    head_m_s: Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)]
    back_m_s: Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)]
    transverse_m_s: Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)]
    basis: Text


class HazardInputs(BaseModel):
    scenario_id: EntityId
    scenario_type: ScenarioType
    bounds: Bounds
    metric_crs: Annotated[str, StringConstraints(pattern=r"^EPSG:32[67][0-9]{2}$")]
    forecast_reference_time: UtcTime
    observations: Annotated[tuple[Observation, ...], Field(min_length=1)]
    wind: Wind
    road_network: RoadNetwork
    sources: Annotated[tuple[SourceMetadata, ...], Field(min_length=1)]
    terrain: SpatialLayer | None = None
    land_cover: SpatialLayer | None = None
    spread_rate_assumption: SpreadRateAssumption | None = None
    # Coarser map-frame cells for regional scenarios that exceed the frame grid budget at the default size.
    frame_cell_size_m: Annotated[float, Field(ge=1, le=2000, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def check_readiness(self) -> "HazardInputs":
        cutoff = self.forecast_reference_time
        source_by_id = {source.source_id: source for source in self.sources}
        if len(source_by_id) != len(self.sources):
            raise ValueError("Source IDs must be unique")
        if len({obs.observation_id for obs in self.observations}) != len(self.observations):
            raise ValueError("Observation IDs must be unique")
        required_sources = {self.road_network.source_id, self.wind.source_id}
        required_sources.update(observation.source_id for observation in self.observations)
        for layer in (self.terrain, self.land_cover):
            if layer is not None:
                required_sources.add(layer.source_id)
        if not required_sources <= source_by_id.keys():
            raise ValueError("An input refers to a missing source")
        for source in self.sources:
            if not source.available_by(cutoff):
                raise ValueError(f"Source {source.source_id} was not verified at the cutoff")
            if (
                self.scenario_type != "synthetic"
                and source.source_id in required_sources
                and source.provenance == "synthetic"
            ):
                raise ValueError("A real scenario cannot use synthetic inputs")
        for observation in self.observations:
            source = source_by_id[observation.source_id]
            if observation.provenance != source.provenance:
                raise ValueError("Observation provenance must match its source")
            if observation.received_at is None or observation.received_at > cutoff:
                raise ValueError("Observation availability exceeds or could not be verified at the cutoff")
            if source.available_at is not None and observation.received_at < source.available_at:
                raise ValueError("Observation availability precedes its source availability")
            if not all(contains(self.bounds, point) for point in observation.positions()):
                raise ValueError("Observation lies outside the scenario bounds")
        if not all(contains(self.bounds, node.position) for node in self.road_network.nodes):
            raise ValueError("Road node lies outside the scenario bounds")
        if not all(contains(self.bounds, point) for edge in self.road_network.edges for point in edge.coordinates):
            raise ValueError("Road geometry lies outside the scenario bounds")
        return self
