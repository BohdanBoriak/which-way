"""Experimental conservative exposure analysis for the forecast's directed road graph."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import floor, isfinite

import numpy as np
from pydantic import TypeAdapter, ValidationError
from pyproj.exceptions import ProjError
from shapely import get_coordinates, prepare, union_all
from shapely.errors import GEOSException
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

from app.engines.contracts import (
    ForecastConfig, ForecastError, ForecastResult, ModeledArrival, PlannerResult, RoadClockEdge, RoadClockMetadata,
)
from app.engines.forecast_field import MetricArrivalField
from app.engines.forecast_spatial import MetricDomain
from app.engines.road_exposure import CIRCLE_SIDES, Contact, ContactSolver, buffered_exposure, covers_geographic_tube
from app.geodata.models import Bounds, Observation, Position, RoadNetwork
from app.scenarios import Destination


_BOUNDS = TypeAdapter(Bounds)
_COORDINATES = TypeAdapter(tuple[Position, ...])
ALGORITHM_VERSION = "road-clock-1.0.0"


class InvalidRoadClockInputs(ForecastError):
    code = "invalid_road_clock_inputs"
    public_message = "Road Clock requires an eligible continuous forecast and valid analysis parameters."


@dataclass(frozen=True)
class RoadClockParameters:
    exposure_buffer_m: float = 30.0
    time_tolerance_s: float = 0.001

    def __post_init__(self) -> None:
        for value, minimum, maximum in (
            (self.exposure_buffer_m, 0, 1000), (self.time_tolerance_s, 1e-5, 1),
        ):
            if type(value) not in (float, int) or not minimum <= value <= maximum:
                raise InvalidRoadClockInputs("Exposure radius or time tolerance is outside the supported range.")


def _unknown(edge_id: str, reason: str, contact: Contact | None = None) -> RoadClockEdge:
    return RoadClockEdge(
        edge_id, "unknown", None, None,
        contact.lower_s if contact else None, contact.upper_s if contact else None,
        reason, reason == "burned_area_restriction",
    )


def classify_contact(edge_id: str, contact: Contact, reference: datetime, horizon: int) -> RoadClockEdge:
    """Use fractional evidence internally and round the public lower bound down."""
    lower, upper = contact.lower_s, contact.upper_s
    if lower is None or not isfinite(lower) or lower < 0 or (
        upper is not None and (not isfinite(upper) or upper < lower)
    ):
        return _unknown(edge_id, "numerical_uncertainty")
    if contact.after_horizon or lower > horizon:
        return RoadClockEdge(edge_id, "not_affected_within_horizon", None, None, lower, upper)
    if upper is None or upper > horizon:
        return _unknown(edge_id, "horizon_uncertain", contact)
    if floor(lower) < 1:
        return _unknown(edge_id, "subsecond_unrepresentable", contact)
    seconds = floor(lower)
    return RoadClockEdge(
        edge_id, "predicted_affected", reference + timedelta(seconds=seconds), seconds, lower, upper,
    )


def _supported_zero(field: MetricArrivalField, inner: BaseGeometry) -> bool:
    if not field.seeds.intersects(inner):
        return False
    overlap = field.seeds.intersection(inner).intersection(field.coverage)
    if overlap.is_empty:
        return False
    witness = overlap.representative_point()
    # Require a positive membership witness in both sets and the actual field mask.
    return (
        inner.covers(witness) and field.seeds.covers(witness)
        and field.sample(witness.x, witness.y) == ModeledArrival(0)
    )


def _edge_exposure(
    edge_id: str, line: LineString, solver: ContactSolver, domain: MetricDomain,
    source_bounds: Bounds | None, forecast_guard_known: bool, burned: BaseGeometry, reference: datetime,
    radius: float,
) -> RoadClockEdge:
    exposure = buffered_exposure(line, radius)
    if not exposure.inner.is_valid or not exposure.outer.is_valid:
        return _unknown(edge_id, "invalid_road_geometry")
    if burned.intersects(exposure.outer):
        return _unknown(edge_id, "burned_area_restriction")
    if source_bounds is None or not covers_geographic_tube(domain, line, exposure.outer_radius_m, source_bounds):
        return _unknown(edge_id, "road_source_coverage_incomplete")
    field = solver.field
    if _supported_zero(field, exposure.inner):
        return RoadClockEdge(edge_id, "already_affected", reference, 0, 0.0, 0.0)
    if (
        not forecast_guard_known or not field.coverage.covers(exposure.outer)
        or not covers_geographic_tube(domain, line, exposure.outer_radius_m, domain.bounds)
    ):
        return _unknown(edge_id, "forecast_coverage_incomplete")
    return classify_contact(edge_id, solver.bounds(exposure), reference, field.horizon_s)


def _known_geographic_guard(field: MetricArrivalField, domain: MetricDomain) -> bool:
    guard = field.geographic_mask
    if guard is None:
        return True
    owner = getattr(guard, "__self__", None)
    return (
        isinstance(owner, MetricDomain) and guard == owner.geographic_mask
        and owner.bounds == domain.bounds and owner.forward.target_crs == domain.forward.target_crs
    )


def projected_burned_areas(
    domain: MetricDomain, observations: tuple[Observation, ...], reference_time: datetime,
) -> BaseGeometry:
    shapes = []
    for observation in observations:
        if (
            observation.observation_type != "burned_area" or observation.geometry.type == "Point"
            or observation.received_at is None
            or not observation.observed_at <= observation.received_at <= reference_time
        ):
            raise InvalidRoadClockInputs("Burned-area evidence must be eligible and polygonal.")
        projected = domain.project(observation.geometry)
        if projected.is_empty or not projected.is_valid or not np.isfinite(get_coordinates(projected)).all():
            raise InvalidRoadClockInputs("Projected burned-area evidence is invalid.")
        shapes.append(projected)
    burned = union_all(shapes)
    prepare(burned)
    return burned


def projected_centerline(domain: MetricDomain, positions: tuple[Position, ...]) -> LineString:
    if len(positions) < 2:
        raise ValueError("Road line requires at least two positions.")
    line = LineString(domain.project_path(positions))
    if not line.is_valid or not isfinite(line.length) or line.length <= 0:
        raise ValueError("Road line requires valid nonzero metric length.")
    return line


def plan(
    forecast: ForecastResult, roads: RoadNetwork, destinations: tuple[Destination, ...], config: ForecastConfig, /,
    *, parameters: RoadClockParameters = RoadClockParameters(),
) -> PlannerResult:
    field, evidence, metadata = forecast.arrival_field, forecast.road_evidence, forecast.metadata
    if (
        not isinstance(field, MetricArrivalField) or evidence is None or metadata is None
        or forecast.reference_time != config.reference_time or forecast.horizon_s != config.horizon_s
        or field.horizon_s != config.horizon_s or field.rates != metadata.rates or field.heading != metadata.grid_heading
    ):
        raise InvalidRoadClockInputs("Forecast context differs from the continuous arrival field.")
    domain = MetricDomain(forecast.metric_crs, forecast.bounds)
    guard_known = _known_geographic_guard(field, domain)
    source = evidence.road_source
    source_bounds = None
    if source is not None and source.source_id == roads.source_id and source.available_by(config.reference_time):
        try:
            source_bounds = _BOUNDS.validate_python(source.coverage, strict=True)
        except ValidationError:
            pass

    burned = projected_burned_areas(domain, evidence.burned_observations, config.reference_time)
    burned_sources = {observation.source_id for observation in evidence.burned_observations}

    solver = ContactSolver(field, parameters.time_tolerance_s)
    cached: dict[tuple[Position, ...], RoadClockEdge] = {}
    result = []
    for edge in roads.edges:
        try:
            coordinates = _COORDINATES.validate_python(edge.coordinates, strict=True)
            key = min(coordinates, coordinates[::-1])
            if key not in cached:
                cached[key] = _edge_exposure(
                    edge.edge_id, projected_centerline(domain, key), solver, domain, source_bounds, guard_known, burned,
                    config.reference_time, parameters.exposure_buffer_m,
                )
            result.append(replace(cached[key], edge_id=edge.edge_id))
        except (ProjError, GEOSException, ValueError):
            result.append(_unknown(edge.edge_id, "geometry_or_numerical_uncertainty"))

    source_ids = tuple(sorted({*metadata.source_ids, roads.source_id, *burned_sources}))
    clock_metadata = RoadClockMetadata(
        ALGORITHM_VERSION, parameters.exposure_buffer_m, CIRCLE_SIDES,
        parameters.time_tolerance_s, metadata.initialization, source_ids,
    )
    limits = (
        f"Road Clock uses an experimental {parameters.exposure_buffer_m:g} m central-line exposure radius.",
        "Roads intersecting the conservative burned-area envelope are restricted pending independent evidence.",
        "Modeled road exposure does not establish real-world traversability.",
    )
    return PlannerResult(tuple(result), forecast.provenance, limits, road_clock_metadata=clock_metadata)
