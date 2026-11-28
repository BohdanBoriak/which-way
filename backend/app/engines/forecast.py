"""Homogeneous analytical wildfire arrival-time experiments."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite
from typing import Literal

from pydantic import TypeAdapter, ValidationError
from pyproj.exceptions import ProjError
from shapely.errors import GEOSException

from app.engines.contracts import (
    DetectionResult, ForecastConfig, ForecastError, ForecastMetadata, ForecastResult, Initialization,
    RoadExposureEvidence, SpreadRates,
)
from app.engines.forecast_field import InvalidSpreadParameters, MetricArrivalField, validate_rates
from app.engines.forecast_spatial import (
    PROJECTION_SPACING_M, InvalidForecastProjection, MetricDomain, forecast_frames, make_grid, project_seeds,
)
from app.geodata.models import Bounds, HazardInputs, SourceMetadata, contains


_BOUNDS = TypeAdapter(Bounds)


@dataclass(frozen=True)
class ForecastParameters:
    model: Literal["M0", "M1"] = "M1"
    base_rate_m_s: float | None = None
    directional_rates: SpreadRates | None = None
    synthetic_wind_gain_s_per_m: float = 0.25
    frame_cell_size_m: float = 60.0


class InvalidForecastInputs(ForecastError):
    code = "invalid_forecast_inputs"
    public_message = "The forecast time grid or input context is invalid."


class InvalidWindCoverage(ForecastError):
    code = "invalid_wind_coverage"
    public_message = "Verified wind coverage is required for the entire forecast area."


class InsufficientInitializationEvidence(ForecastError):
    code = "insufficient_initialization_evidence"
    public_message = "The forecast lacks verified initialization evidence at the reference time."
    initialization = Initialization("insufficient_initialization_evidence")


class UnconfiguredSpreadRates(ForecastError):
    code = "forecast_spread_rates_unconfigured"
    public_message = "Observed scenarios require explicitly configured experimental spread rates."


def _utc_time(value: datetime | None) -> bool:
    return isinstance(value, datetime) and value.utcoffset() == timedelta(0)


def _source_ready(source: SourceMetadata, reference: datetime) -> bool:
    evidence = source.availability_evidence
    return (
        _utc_time(source.observed_at) and _utc_time(source.available_at) and source.available_by(reference)
        and (source.provenance == "synthetic" or (isinstance(evidence, str) and bool(evidence.strip())))
    )


def _require_wind_coverage(source: SourceMetadata, scenario_bounds: Bounds) -> None:
    try:
        coverage = _BOUNDS.validate_python(source.coverage, strict=True)
    except ValidationError as error:
        raise InvalidWindCoverage("The wind source has invalid or missing geographic bounds.") from error
    west, south, east, north = scenario_bounds
    if not (contains(coverage, (west, south)) and contains(coverage, (east, north))):
        raise InvalidWindCoverage("Declared wind bounds do not cover the entire scenario.")


def _initialization(detection: DetectionResult, inputs: HazardInputs) -> Initialization:
    synthetic = inputs.scenario_type == "synthetic"
    provenance = "synthetic" if synthetic else "observed"
    if (
        inputs.scenario_type not in ("synthetic", "historical", "current")
        or detection.provenance != provenance or not detection.spread_seeds
        or len(detection.seed_observation_ids) != len(detection.spread_seeds)
        or len(set(detection.seed_observation_ids)) != len(detection.seed_observation_ids)
    ):
        raise InsufficientInitializationEvidence("Expected attributed seeds for the selected scenario.")

    observations = {item.observation_id: item for item in inputs.observations}
    source_by_id = {source.source_id: source for source in inputs.sources}
    timings = {item.observation_id: item for item in detection.observation_timings}
    if len(observations) != len(inputs.observations) or len(source_by_id) != len(inputs.sources) or (
        len(timings) != len(detection.observation_timings)
    ):
        raise InsufficientInitializationEvidence("Seed evidence identifiers are ambiguous.")
    seed_timings = []
    expected_kind = "synthetic_ignition" if synthetic else "active_fire"
    reference = inputs.forecast_reference_time
    for identifier, geometry in zip(detection.seed_observation_ids, detection.spread_seeds):
        item, timing = observations.get(identifier), timings.get(identifier)
        if (
            item is None or timing is None or item.geometry != geometry or item.provenance != provenance
            or item.observation_type != expected_kind or item.received_at is None
            or not _utc_time(item.observed_at) or not _utc_time(item.received_at)
            or not item.observed_at <= item.received_at <= reference
            or timing.observed_at != item.observed_at or timing.received_at != item.received_at
            or timing.source_id != item.source_id
            or timing.observation_age_s != (reference - item.observed_at).total_seconds()
            or timing.availability_latency_s != (item.received_at - item.observed_at).total_seconds()
            or timing.availability_lag_s != (reference - item.received_at).total_seconds()
        ):
            raise InsufficientInitializationEvidence("Seed geometry and timing must match cutoff-eligible observations.")
        source = source_by_id.get(item.source_id)
        if (
            source is None or source.provenance != provenance or not _source_ready(source, reference)
            or source.available_at is None or source.available_at > item.received_at
        ):
            raise InsufficientInitializationEvidence("Seed source availability is unverified.")
        seed_timings.append(timing)

    if {item.source_id for item in seed_timings} != set(detection.source_ids) or (
        synthetic and len(seed_timings) != 1
    ):
        raise InsufficientInitializationEvidence("Seed lineage does not match the detection result.")
    if synthetic:
        return Initialization("synthetic_demonstration", tuple(seed_timings))
    kind = "experimental_historical_initialization" if inputs.scenario_type == "historical" else "experimental_observed_initialization"
    return Initialization(kind, tuple(seed_timings))


def _rates(parameters: ForecastParameters, inputs: HazardInputs) -> tuple[SpreadRates, str, float | None, float | None]:
    synthetic = inputs.scenario_type == "synthetic"
    base = parameters.base_rate_m_s
    if base is None and synthetic:
        base = 0.5
    elif base is not None:
        validate_rates(SpreadRates(base, base, base))

    if parameters.model == "M0" or inputs.wind.wind_speed_m_s == 0:
        if base is None:
            raise UnconfiguredSpreadRates("The isotropic experiment requires a baseline rate.")
        rates = SpreadRates(base, base, base)
        if parameters.directional_rates is not None and parameters.directional_rates != rates:
            raise InvalidSpreadParameters("Calm or isotropic configurations require equal rates.")
        return rates, "synthetic_baseline" if parameters.base_rate_m_s is None else "explicit_experiment", base, None

    explicit = parameters.directional_rates
    if explicit is not None:
        validate_rates(explicit)
        return explicit, "explicit_experiment", base, None
    assumption = inputs.spread_rate_assumption
    if not synthetic and assumption is not None:
        rates = SpreadRates(float(assumption.head_m_s), float(assumption.back_m_s), float(assumption.transverse_m_s))
        validate_rates(rates)
        return rates, "scenario_assumption", base, None
    if not synthetic:
        raise UnconfiguredSpreadRates("The anisotropic observed experiment requires explicit directional rates.")
    gain = parameters.synthetic_wind_gain_s_per_m
    if not isfinite(gain) or not 0 <= gain <= 10:
        raise InvalidSpreadParameters("The experimental wind gain is outside the supported range.")
    factor = 1 + gain * inputs.wind.wind_speed_m_s
    rates = SpreadRates(base * factor, base / factor, base)
    validate_rates(rates)
    return rates, "synthetic_wind_experiment", base, gain


def forecast(
    detection: DetectionResult, inputs: HazardInputs, config: ForecastConfig, /,
    *, parameters: ForecastParameters = ForecastParameters(),
) -> ForecastResult:
    reference, horizon, step = config.reference_time, config.horizon_s, config.step_s
    if (
        not _utc_time(reference) or not _utc_time(inputs.forecast_reference_time) or reference != inputs.forecast_reference_time
        or type(horizon) is not int or type(step) is not int or not 0 < step <= horizon <= 86_400
        or horizon % step or horizon // step + 1 > 289 or detection.bounds != inputs.bounds
    ):
        raise InvalidForecastInputs("Reference time, spatial bounds, or output time grid is invalid.")
    try:
        reference + timedelta(seconds=horizon)
    except OverflowError as error:
        raise InvalidForecastInputs("The forecast end of horizon exceeds the supported datetime range.") from error
    if parameters.model not in ("M0", "M1") or not isfinite(parameters.frame_cell_size_m) or not 1 <= parameters.frame_cell_size_m <= 2000:
        raise InvalidSpreadParameters("Unknown model or unsupported frame cell size.")

    initialization = _initialization(detection, inputs)
    source_ids = set(detection.source_ids)
    wind = inputs.wind
    wind_source = None
    if parameters.model == "M1":
        wind_source = next((source for source in inputs.sources if source.source_id == wind.source_id), None)
        if (
            not _utc_time(wind.valid_at) or wind.valid_at != reference or not isfinite(wind.wind_speed_m_s) or wind.wind_speed_m_s < 0
            or not isfinite(wind.wind_from_deg) or not 0 <= wind.wind_from_deg < 360
            or wind_source is None or not _source_ready(wind_source, reference)
            or (inputs.scenario_type != "synthetic" and wind_source.provenance == "synthetic")
        ):
            raise InvalidForecastInputs("Wind must have valid direction, speed, and availability at the forecast reference.")
        _require_wind_coverage(wind_source, inputs.bounds)
        source_ids.add(wind_source.source_id)
    rates, basis, base, gain = _rates(parameters, inputs)
    offsets = range(0, horizon + 1, step)
    try:
        domain = MetricDomain(inputs.metric_crs, inputs.bounds)
        heading = domain.wind_heading(wind.wind_from_deg) if parameters.model == "M1" and wind.wind_speed_m_s else (1.0, 0.0)
        seeds = project_seeds(domain, detection.spread_seeds)
        field = MetricArrivalField(seeds, domain.coverage, horizon, rates, heading, domain.geographic_mask)
        cell_size = max(parameters.frame_cell_size_m, inputs.frame_cell_size_m or 0.0)
        grid = make_grid(domain, cell_size, len(offsets), field.work_per_sample)
        frames = forecast_frames(field, domain, grid, offsets)
    except (ProjError, GEOSException) as error:
        raise InvalidForecastProjection("Metric transformation or geometry evaluation failed.") from error

    limits = [
        "Experimental homogeneous propagation. The coefficients are scenario assumptions without wildfire calibration.",
        "Initialization is applied at the reference time. Fire evolution before it and sensor footprint uncertainty remain unresolved.",
        "The field uses no terrain, fuel, slope, dynamic moisture, or changes in wind.",
        "Map frames approximate cumulative model arrival using cell centers. Use the continuous field for exposure calculations.",
    ]
    if basis == "scenario_assumption" and inputs.spread_rate_assumption is not None:
        limits.append(f"Spread rates are a scenario assumption: {inputs.spread_rate_assumption.basis}")
    limits.extend(
        f"[{source.source_id}] {limitation}"
        for source in inputs.sources if source.source_id in source_ids for limitation in source.limitations
    )
    metadata = ForecastMetadata(
        initialization, parameters.model, rates, basis, base, gain,
        wind.wind_speed_m_s, wind.wind_from_deg, heading, grid,
        tuple(domain.coverage.exterior.coords), PROJECTION_SPACING_M, step, tuple(sorted(source_ids)),
    )
    return ForecastResult(
        field, inputs.metric_crs, domain.bounds, reference, horizon,
        f"homogeneous_{parameters.model.lower()}", "1.0.0", frames,
        "synthetic" if inputs.scenario_type == "synthetic" else "modeled", tuple(limits), metadata,
        RoadExposureEvidence(
            next((source for source in inputs.sources if source.source_id == inputs.road_network.source_id), None),
            detection.burned_observations,
        ),
    )
