from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from shapely.geometry import shape

from app.engines.contracts import DetectionResult, ForecastConfig, ForecastResult, PlannerResult, UnsupportedManifestSource
from app.engines.destinations import eligible_destination
from app.forecasts.models import ForecastSnapshot, experiment_observations
from app.geodata.models import ObservationGeometry, Point


@dataclass(frozen=True)
class Publication:
    forecast_id: str
    incident_id: str
    scenario_id: str
    created_at: str
    config: ForecastConfig
    deadline_snapshot: ForecastSnapshot | None = None

    @property
    def url_prefix(self) -> str:
        return f"/data/forecasts/{self.forecast_id}/"

    @property
    def manifest_version(self) -> Literal["1.0", "1.1"]:
        return "1.1" if self.deadline_snapshot is not None else "1.0"


@dataclass(frozen=True)
class Artifact:
    filename: str
    content: dict[str, Any]


def utc(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _feature(geometry: dict, properties: dict) -> dict:
    return {"type": "Feature", "geometry": geometry, "properties": properties}


def twice_signed_ring_area(ring: Sequence[Sequence[float]]) -> float:
    """Return the signed coordinate-plane sum for winding, with no area unit conversion."""
    x0, y0 = ring[0]
    return sum(
        (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        for (x1, y1), (x2, y2) in zip(ring, ring[1:])
    )


def _public_geometry(geometry: ObservationGeometry) -> dict:
    data = geometry.model_dump(mode="json")
    if isinstance(geometry, Point):
        return data
    polygons = (data["coordinates"],) if geometry.type == "Polygon" else data["coordinates"]
    # Check closure before constructing GEOS geometry, as its constructor can close a ring.
    if any(len(ring) < 4 or ring[0] != ring[-1] for polygon in polygons for ring in polygon):
        raise ValueError("Polygon rings must already be closed before publication.")
    if not shape(data).is_valid:
        raise ValueError("Invalid polygon topology in public GeoJSON.")
    for polygon in polygons:
        for index, ring in enumerate(polygon):
            winding = twice_signed_ring_area(ring)
            if (index == 0 and winding < 0) or (index > 0 and winding > 0):
                ring.reverse()
    return data


def build_artifacts(
    publication: Publication, snapshot: ForecastSnapshot, detection: DetectionResult,
    forecast: ForecastResult, planner: PlannerResult,
) -> tuple[Artifact, ...]:
    inputs = snapshot.inputs
    if (
        forecast.reference_time != publication.config.reference_time
        or forecast.horizon_s != publication.config.horizon_s
        or forecast.metric_crs != inputs.metric_crs
        or forecast.bounds != inputs.bounds
        or detection.bounds != inputs.bounds
    ):
        raise ValueError("Engine output differs from the input reference time, horizon, metric CRS, or scenario bounds.")

    artifacts: list[Artifact] = []
    layers: list[dict] = []

    def add_layer(role: str, title: str, features: list[dict], source_ids: set[str],
                  provenance: set[str], temporal: str | None = None, *, filename: str | None = None) -> None:
        name = filename or role + ".geojson"
        artifacts.append(Artifact(name, {
            "type": "FeatureCollection", "forecast_id": publication.forecast_id,
            "role": role, "features": features,
        }))
        layer = {
            "id": role, "title": title, "role": role, "format": "geojson",
            "url": publication.url_prefix + name, "source_ids": sorted(source_ids), "provenance": sorted(provenance),
        }
        if temporal is not None:
            layer["temporal"] = {"kind": temporal}
        layers.append(layer)

    # A previously stored snapshot may still contain the inactive catalog ignition.
    observations = experiment_observations(inputs.observations, snapshot.initial)
    add_layer(
        "observations", "Fire observations",
        [_feature(_public_geometry(item.geometry), item.model_dump(mode="json", exclude={"geometry"}))
         for item in observations],
        {item.source_id for item in observations}, {item.provenance for item in observations}, "observation_time",
    )
    forecast_sources = (
        set(forecast.metadata.source_ids) if forecast.metadata is not None
        else {*detection.source_ids, inputs.wind.source_id}
    )
    add_layer(
        "hazard_forecast", "Modeled hazard",
        [_feature(_public_geometry(frame.geometry), {
            "forecast_id": publication.forecast_id, "offset_s": frame.offset_s,
            "valid_at": utc(forecast.reference_time + timedelta(seconds=frame.offset_s)),
            "result_type": "model_output", "provenance": forecast.provenance,
        }) for frame in forecast.frames if frame.geometry is not None],
        forecast_sources, {forecast.provenance}, "forecast_frames",
    )

    road_graph = {edge.edge_id: edge for edge in inputs.road_network.edges}
    if {edge.edge_id for edge in planner.road_clock} != road_graph.keys():
        raise ValueError("Road Clock must describe every directed edge of the snapshot graph.")
    road_sources = (
        set(planner.road_clock_metadata.source_ids) if planner.road_clock_metadata is not None
        else {*forecast_sources, inputs.road_network.source_id}
    )
    add_layer(
        "road_clock", "Road Clock",
        [_feature(
            {"type": "LineString", "coordinates": road_graph[edge.edge_id].coordinates},
            {
                "forecast_id": publication.forecast_id, "edge_id": edge.edge_id,
                "hazard_arrival_time": utc(edge.hazard_arrival_time) if edge.hazard_arrival_time else None,
                "seconds_to_hazard": edge.seconds_to_hazard, "availability_status": edge.availability_status,
                "provenance": planner.provenance,
            },
        ) for edge in planner.road_clock],
        road_sources,
        {planner.provenance}, "hazard_arrival",
    )
    if snapshot.destinations:
        add_layer(
            "evacuation_points", "Evacuation points",
            [_feature(item.position.model_dump(mode="json"), item.model_dump(mode="json", exclude={"position"}))
             for item in snapshot.destinations],
            {item.source for item in snapshot.destinations}, {item.provenance for item in snapshot.destinations},
        )

    limitations = (*detection.limitations, *forecast.limitations, *planner.limitations)
    if publication.deadline_snapshot is not None:
        by_node = {node.node_id: node.position for node in inputs.road_network.nodes}
        add_layer(
            "evacuation_deadlines", "Evacuation deadlines",
            [_feature({"type": "Point", "coordinates": by_node[item.node_id]}, {
                "forecast_id": publication.forecast_id, "node_id": item.node_id, "status": item.status,
                "latest_departure_time": utc(item.latest_departure) if item.latest_departure is not None else None,
                "provenance": planner.provenance,
            }) for item in planner.deadlines],
            road_sources | {item.source for item in snapshot.destinations if eligible_destination(item, inputs.scenario_type)},
            {planner.provenance}, "latest_departure", filename="evacuation-deadlines.geojson",
        )
        limitations += (
            "Evacuation deadlines are experimental operator planning evidence. Follow current authority instructions.",
            f"The deadline analysis uses a {snapshot.evacuation_preview_margin_s:g} s demonstration routing margin.",
        )

    used_sources = {source_id for layer in layers for source_id in layer["source_ids"]}
    manifest_sources = tuple(source for source in inputs.sources if source.source_id in used_sources)
    if any(source.provenance == "modeled" for source in manifest_sources):
        raise UnsupportedManifestSource()
    manifest = {
        "schema_version": publication.manifest_version, "forecast_id": publication.forecast_id,
        "incident_id": publication.incident_id, "scenario_id": publication.scenario_id,
        "scenario_type": inputs.scenario_type, "hazard_type": "wildfire",
        "created_at": publication.created_at, "forecast_reference_time": utc(forecast.reference_time),
        "forecast_horizon_s": forecast.horizon_s, "forecast_step_s": publication.config.step_s,
        "bounds": inputs.bounds, "model": {"name": forecast.model_name, "version": forecast.model_version},
        "sources": [
            {**source.model_dump(mode="json", include={
                "source_id", "name", "provenance", "dataset_reference", "observed_at",
            }), "received_at": utc(source.available_at) if source.available_at else None}
            for source in manifest_sources
        ],
        "limitations": list(dict.fromkeys(limitations)),
        "layers": layers,
    }
    return (Artifact("manifest.json", manifest), *artifacts)
