"""Private storage contract for the versioned, directed Road Clock result."""

import json
from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from math import floor, isfinite
from typing import Literal

from pydantic import TypeAdapter
from pyproj.exceptions import ProjError
from shapely.errors import GEOSException

from app.engines.contracts import Initialization, RoadClockEdge, RoadClockMetadata
from app.engines.forecast_spatial import MetricDomain
from app.engines.road_clock import ALGORITHM_VERSION, RoadClockParameters, projected_burned_areas, projected_centerline
from app.engines.road_exposure import CIRCLE_SIDES, buffered_exposure
from app.forecasts.models import ForecastSnapshot, StartForecast
from app.geodata.models import Observation, Position


class InvalidRoadClockRecord(ValueError):
    pass


@dataclass(frozen=True)
class RoadClockRecord:
    reference_time: datetime
    horizon_s: int
    model: Literal["M0", "M1"]
    edges: tuple[RoadClockEdge, ...]
    metadata: RoadClockMetadata


_EDGE_FIELDS = {field.name for field in fields(RoadClockEdge)}
_INITIALIZATION_FIELDS = {field.name for field in fields(Initialization)}
_METADATA_FIELDS = {field.name for field in fields(RoadClockMetadata)}
_RECORD_FIELDS = {field.name for field in fields(RoadClockRecord)}
CLOCK_RECORD = TypeAdapter(RoadClockRecord)


def decode_record(payload: str) -> RoadClockRecord:
    value = json.loads(payload)
    if not isinstance(value, dict) or value.keys() != _RECORD_FIELDS:
        raise InvalidRoadClockRecord("Road Clock record fields are incomplete or unsupported.")
    metadata, edges = value["metadata"], value["edges"]
    if not isinstance(metadata, dict) or metadata.keys() != _METADATA_FIELDS:
        raise InvalidRoadClockRecord("Road Clock metadata fields are incomplete or unsupported.")
    initialization = metadata["initialization"]
    if not isinstance(initialization, dict) or initialization.keys() != _INITIALIZATION_FIELDS:
        raise InvalidRoadClockRecord("Road Clock initialization fields are incomplete or unsupported.")
    if not isinstance(edges, list) or any(not isinstance(edge, dict) or edge.keys() != _EDGE_FIELDS for edge in edges):
        raise InvalidRoadClockRecord("Road Clock edge fields are incomplete or unsupported.")
    return CLOCK_RECORD.validate_json(payload, strict=True)


UNKNOWN_WITHOUT_BOUNDS = {
    "invalid_road_geometry", "road_source_coverage_incomplete", "forecast_coverage_incomplete",
    "numerical_uncertainty", "geometry_or_numerical_uncertainty", "burned_area_restriction",
}
INITIALIZATION_KIND = {
    "synthetic": "synthetic_demonstration",
    "historical": "experimental_historical_initialization",
    "current": "experimental_observed_initialization",
}


def _validate_edge(edge: RoadClockEdge, reference: datetime, horizon: int, model: Literal["M0", "M1"]) -> None:
    lower, upper = edge.lower_bound_s, edge.upper_bound_s
    if (
        any(value is not None and (not isfinite(value) or value < 0) for value in (lower, upper))
        or (upper is not None and (lower is None or upper < lower))
    ):
        raise InvalidRoadClockRecord("Road Clock bounds must be finite, nonnegative, and ordered.")
    status, reason = edge.availability_status, edge.reason
    restricted = reason == "burned_area_restriction"
    if edge.burned_area_restricted != restricted:
        raise InvalidRoadClockRecord("Road Clock restriction flag and reason disagree.")

    seconds = None
    match status:
        case "already_affected":
            valid = reason is None and lower == upper == 0
            seconds = 0
        case "predicted_affected":
            valid = reason is None and lower is not None and upper is not None and 1 <= lower <= upper <= horizon
            if valid:
                seconds = floor(lower)
        case "not_affected_within_horizon":
            # M0 may bound contact after H. The M1 absence certificate records precisely H as its lower bound.
            valid = reason is None and lower is not None and (
                (upper is None and lower == horizon and model == "M1") or (upper is not None and lower > horizon)
            )
        case "unknown":
            if reason == "horizon_uncertain":
                valid = lower is not None and lower <= horizon and (upper is None or upper > horizon)
            elif reason == "subsecond_unrepresentable":
                valid = lower is not None and lower < 1 and upper is not None and 0 < upper <= horizon
            else:
                valid = reason in UNKNOWN_WITHOUT_BOUNDS and lower is None and upper is None
        case _:
            valid = False

    arrival = reference + timedelta(seconds=seconds) if seconds is not None else None
    if not valid or edge.seconds_to_hazard != seconds or (
        edge.hazard_arrival_time != arrival
        or (edge.hazard_arrival_time is not None and edge.hazard_arrival_time.utcoffset() != timedelta(0))
    ):
        raise InvalidRoadClockRecord("Road Clock status, arrival clock, and bounds disagree.")


def _validate_burned_intersections(
    record: RoadClockRecord, snapshot: ForecastSnapshot, observations: tuple[Observation, ...],
) -> None:
    inputs = snapshot.inputs
    try:
        domain = MetricDomain(inputs.metric_crs, inputs.bounds)
        burned = projected_burned_areas(domain, observations, record.reference_time)
    except (ProjError, GEOSException) as error:
        raise InvalidRoadClockRecord("Road Clock could not validate the burned-area evidence.") from error
    checked: dict[tuple[Position, ...], bool | None] = {}
    for result, edge in zip(record.edges, inputs.road_network.edges, strict=True):
        key = min(edge.coordinates, edge.coordinates[::-1])
        if key not in checked:
            try:
                line = projected_centerline(domain, key)
                exposure = buffered_exposure(line, record.metadata.exposure_buffer_m)
                checked[key] = (
                    burned.intersects(exposure.outer) if exposure.inner.is_valid and exposure.outer.is_valid else None
                )
            except (ProjError, GEOSException, ValueError):
                checked[key] = None
        expected = checked[key]
        if expected is None:
            if result.reason not in {"invalid_road_geometry", "geometry_or_numerical_uncertainty"}:
                raise InvalidRoadClockRecord("Road Clock could not verify the edge against burned areas.")
        elif result.burned_area_restricted != expected:
            raise InvalidRoadClockRecord("Road Clock restriction differs from the snapshot burned geometry.")


def validate_record(record: RoadClockRecord, snapshot: ForecastSnapshot, request: StartForecast) -> None:
    inputs, metadata = snapshot.inputs, record.metadata
    reference, horizon = record.reference_time, record.horizon_s
    graph = inputs.road_network
    if (
        reference.utcoffset() != timedelta(0)
        or reference != inputs.forecast_reference_time or reference != inputs.wind.valid_at
        or reference != request.forecast_reference_time or horizon != request.forecast_horizon_s
    ):
        raise InvalidRoadClockRecord("Road Clock reference time or horizon differs from the forecast.")
    if tuple(edge.edge_id for edge in record.edges) != tuple(edge.edge_id for edge in graph.edges):
        raise InvalidRoadClockRecord("Road Clock must match every directed snapshot edge in order.")
    if metadata.algorithm_version != ALGORITHM_VERSION or metadata.buffer_sides != CIRCLE_SIDES:
        raise InvalidRoadClockRecord("Road Clock algorithm or buffer metadata is unsupported.")
    RoadClockParameters(metadata.exposure_buffer_m, metadata.time_tolerance_s)

    initialization = metadata.initialization
    synthetic = inputs.scenario_type == "synthetic"
    if (
        initialization.kind != INITIALIZATION_KIND[inputs.scenario_type]
        or initialization.pre_reference_evolution_resolved or initialization.eligible_for_operational_decisions
    ):
        raise InvalidRoadClockRecord("Road Clock initialization exceeds the supported evidence.")
    initial = snapshot.initial
    seeds = {initial.observation_id: initial} if synthetic else {
        item.observation_id: item for item in inputs.observations
        if item.observation_type == "active_fire" and item.source_id == initial.source_id
        and item.observed_at == initial.observed_at
    }
    timings = initialization.seed_timings
    if not seeds or len(timings) != len(seeds) or {timing.observation_id for timing in timings} != seeds.keys():
        raise InvalidRoadClockRecord("Road Clock seed evidence differs from the forecast snapshot.")
    for timing in timings:
        seed = seeds[timing.observation_id]
        received = seed.received_at
        if (
            received is None or not seed.observed_at <= received <= reference
            or (synthetic and seed.observation_type != "synthetic_ignition")
            or timing.source_id != seed.source_id
            or timing.observed_at != seed.observed_at or timing.received_at != received
            or timing.observed_at.utcoffset() != timedelta(0) or timing.received_at.utcoffset() != timedelta(0)
            or timing.observation_age_s != (reference - seed.observed_at).total_seconds()
            or timing.availability_latency_s != (received - seed.observed_at).total_seconds()
            or timing.availability_lag_s != (reference - received).total_seconds()
        ):
            raise InvalidRoadClockRecord("Road Clock seed timing or provenance differs from the snapshot.")

    burned = tuple(item for item in inputs.observations if item.observation_type == "burned_area")
    burned_sources = {item.source_id for item in burned}
    required = {graph.source_id, *burned_sources, *(seed.source_id for seed in seeds.values())}
    if record.model == "M1":
        required.add(inputs.wind.source_id)
    if metadata.source_ids != tuple(sorted(required)):
        raise InvalidRoadClockRecord("Road Clock source metadata differs from the forecast inputs.")
    for edge in record.edges:
        _validate_edge(edge, reference, horizon, record.model)
        if edge.burned_area_restricted and not burned_sources:
            raise InvalidRoadClockRecord("Road Clock burned-area restriction has no snapshot evidence.")
    if burned:
        _validate_burned_intersections(record, snapshot, burned)
