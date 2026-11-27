from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.engines.contracts import DetectionResult, ForecastConfig, ForecastResult, PlannerResult
from app.forecasts.models import ForecastSnapshot, experiment_observations


@dataclass(frozen=True)
class Publication:
    forecast_id: str
    incident_id: str
    scenario_id: str
    created_at: str
    config: ForecastConfig

    @property
    def url_prefix(self) -> str:
        return f"/data/forecasts/{self.forecast_id}/"


@dataclass(frozen=True)
class Artifact:
    filename: str
    content: dict[str, Any]


def utc(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _feature(geometry: dict, properties: dict) -> dict:
    return {"type": "Feature", "geometry": geometry, "properties": properties}


def build_artifacts(
    publication: Publication, snapshot: ForecastSnapshot, detection: DetectionResult,
    forecast: ForecastResult, planner: PlannerResult,
) -> tuple[Artifact, ...]:
    inputs = snapshot.inputs
    if (
        forecast.reference_time != publication.config.reference_time
        or forecast.horizon_s != publication.config.horizon_s
        or forecast.metric_crs != inputs.metric_crs
    ):
        raise ValueError("Engine output differs from the input reference time, horizon, or metric CRS.")

    artifacts: list[Artifact] = []
    layers: list[dict] = []

    def add_layer(role: str, title: str, features: list[dict], source_ids: set[str],
                  provenance: set[str], temporal: str | None = None) -> None:
        name = role + ".geojson"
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
        [_feature(item.geometry.model_dump(mode="json"), item.model_dump(mode="json", exclude={"geometry"}))
         for item in observations],
        {item.source_id for item in observations}, {item.provenance for item in observations}, "observation_time",
    )
    forecast_sources = {*detection.source_ids, inputs.wind.source_id}
    forecast_sources.update(layer.source_id for layer in (inputs.terrain, inputs.land_cover) if layer is not None)
    add_layer(
        "hazard_forecast", "Modeled hazard",
        [_feature(frame.geometry.model_dump(mode="json"), {
            "forecast_id": publication.forecast_id, "offset_s": frame.offset_s,
            "valid_at": utc(forecast.reference_time + timedelta(seconds=frame.offset_s)),
            "result_type": "model_output", "provenance": forecast.provenance,
        }) for frame in forecast.frames],
        forecast_sources, {forecast.provenance}, "forecast_frames",
    )

    road_graph = {edge.edge_id: edge for edge in inputs.road_network.edges}
    if {edge.edge_id for edge in planner.road_clock} != road_graph.keys():
        raise ValueError("Road Clock must describe every directed edge of the snapshot graph.")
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
        {*forecast_sources, inputs.road_network.source_id}, {planner.provenance}, "hazard_arrival",
    )
    if snapshot.destinations:
        add_layer(
            "evacuation_points", "Evacuation points",
            [_feature(item.position.model_dump(mode="json"), item.model_dump(mode="json", exclude={"position"}))
             for item in snapshot.destinations],
            {item.source for item in snapshot.destinations}, {item.provenance for item in snapshot.destinations},
        )

    manifest = {
        "schema_version": "1.0", "forecast_id": publication.forecast_id,
        "incident_id": publication.incident_id, "scenario_id": publication.scenario_id,
        "scenario_type": inputs.scenario_type, "hazard_type": "wildfire",
        "created_at": publication.created_at, "forecast_reference_time": utc(forecast.reference_time),
        "forecast_horizon_s": forecast.horizon_s, "forecast_step_s": publication.config.step_s,
        "bounds": inputs.bounds, "model": {"name": forecast.model_name, "version": forecast.model_version},
        "sources": [
            {**source.model_dump(mode="json", include={
                "source_id", "name", "provenance", "dataset_reference", "observed_at",
            }), "received_at": utc(source.available_at) if source.available_at else None}
            for source in inputs.sources
        ],
        "limitations": list(dict.fromkeys((*detection.limitations, *forecast.limitations, *planner.limitations))),
        "layers": layers,
    }
    return (Artifact("manifest.json", manifest), *artifacts)
