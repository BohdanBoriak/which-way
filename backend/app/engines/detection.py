"""Interpret prepared wildfire observations using the P0 initialization policy."""

from datetime import datetime, timedelta

from pydantic import TypeAdapter, ValidationError
from shapely.errors import GEOSException
from shapely.geometry import shape

from app.engines.contracts import DetectionError, DetectionResult, ObservationTiming, SourceCoverage
from app.geodata.models import Bounds, HazardInputs, MultiPolygon, Observation, Point, Polygon, SourceMetadata, contains


class InsufficientSpreadSeeds(DetectionError):
    code = "insufficient_spread_seeds"
    public_message = "The selected observation supplies no confirmed evidence for spread initialization."


class InvalidInitialObservation(DetectionError):
    code = "invalid_initial_observation"
    public_message = "The selected observation cannot initialize this forecast."


class ObservationAvailabilityError(DetectionError):
    code = "observation_availability_unverified"
    public_message = "Observation or source availability at the forecast cutoff could not be verified."


class ObservationCoverageError(DetectionError):
    code = "observation_outside_coverage"
    public_message = "An observation lies outside valid scenario or source coverage."


class InvalidObservationGeometry(DetectionError):
    code = "invalid_observation_geometry"
    public_message = "An observation has invalid geometry."


class ObservationProvenanceError(DetectionError):
    code = "invalid_observation_provenance"
    public_message = "Observation provenance is incompatible with its type, source, or scenario."


class InvalidDetectionTime(DetectionError):
    code = "invalid_detection_time"
    public_message = "Detection requires the UTC forecast reference time from the input snapshot."


class InvalidDetectionInputs(DetectionError):
    code = "invalid_detection_inputs"
    public_message = "Detection received invalid scenario or observation metadata."


_BOUNDS = TypeAdapter(Bounds)
_ALLOWED_GEOMETRIES = {
    "active_fire": (Point, Polygon, MultiPolygon),
    "thermal_anomaly": (Point,),
    "burned_area": (Polygon, MultiPolygon),
    "synthetic_ignition": (Point,),
}


def _is_utc(value: datetime | None) -> bool:
    return isinstance(value, datetime) and value.utcoffset() == timedelta(0)


def validate_observation_geometry(observation: Observation, scenario: Bounds, coverage: Bounds) -> None:
    """Check spatial evidence independently of cutoff eligibility, including for archived candidates."""
    geometry = observation.geometry
    if not isinstance(geometry, _ALLOWED_GEOMETRIES.get(observation.observation_type, ())):
        raise InvalidObservationGeometry("Geometry is incompatible with its observation type.")

    # Revalidate raw coordinates with the shared WGS84 and ring rules before GEOS can close a ring.
    raw_geometry = {"type": geometry.type, "coordinates": geometry.coordinates}
    try:
        type(geometry).model_validate(raw_geometry, strict=True)
    except ValidationError as error:
        raise InvalidObservationGeometry("Expected finite WGS84 longitude/latitude coordinates and closed rings.") from error

    positions = observation.positions()
    if not all(contains(scenario, position) for position in positions):
        raise ObservationCoverageError("Observation lies outside the scenario bounds.")
    if not all(contains(coverage, position) for position in positions):
        raise ObservationCoverageError("Observation lies outside the declared source bounds.")

    if not isinstance(geometry, Point):
        try:
            valid = shape(raw_geometry).is_valid
        except GEOSException as error:
            raise InvalidObservationGeometry("Polygonal observation could not be validated.") from error
        if not valid:
            raise InvalidObservationGeometry("Polygonal observation has invalid topology.")


def _source_coverage(source: SourceMetadata, reference_time: datetime) -> Bounds:
    if (
        not _is_utc(source.observed_at) or not _is_utc(source.available_at)
        or not source.available_by(reference_time)
        or (source.provenance == "observed" and not (source.availability_evidence or "").strip())
    ):
        raise ObservationAvailabilityError("Observation source availability at the forecast cutoff is unverified.")
    try:
        return _BOUNDS.validate_python(source.coverage, strict=True)
    except ValidationError as error:
        raise ObservationCoverageError("Source coverage must be valid WGS84 bounds.") from error


def _observation_timing(observation: Observation, source: SourceMetadata, reference_time: datetime) -> ObservationTiming:
    observed, received = observation.observed_at, observation.received_at
    if (
        not _is_utc(observed) or received is None or not _is_utc(received)
        or not observed <= received <= reference_time
        or source.available_at is None or source.available_at > received
    ):
        raise ObservationAvailabilityError("Observation acquisition or availability is outside the verified forecast cutoff.")
    return ObservationTiming(
        observation.observation_id, observation.source_id, observed, received,
        (reference_time - observed).total_seconds(),
        (received - observed).total_seconds(),
        (reference_time - received).total_seconds(),
    )


def detect(inputs: HazardInputs, initial: Observation, reference_time: datetime) -> DetectionResult:
    if not _is_utc(reference_time) or not _is_utc(inputs.forecast_reference_time) or reference_time != inputs.forecast_reference_time:
        raise InvalidDetectionTime("Detection requires the UTC forecast reference time from the input snapshot.")
    if inputs.scenario_type not in ("synthetic", "historical", "current"):
        raise InvalidDetectionInputs("Unknown scenario type.")
    sources = {source.source_id: source for source in inputs.sources}
    observations = sorted(inputs.observations, key=lambda item: item.observation_id)
    if len(sources) != len(inputs.sources) or len({item.observation_id for item in observations}) != len(observations):
        raise InvalidDetectionInputs("Source and observation IDs must be unique.")
    if initial not in observations:
        raise InvalidInitialObservation("The selected observation must match one in the input snapshot.")
    try:
        bounds = _BOUNDS.validate_python(inputs.bounds, strict=True)
    except ValidationError as error:
        raise ObservationCoverageError("Scenario coverage must be valid WGS84 bounds.") from error

    timings: list[ObservationTiming] = []
    source_bounds: dict[str, Bounds] = {}
    for item in observations:
        source = sources.get(item.source_id)
        if source is None:
            raise InvalidDetectionInputs("Observation references an unknown source.")
        expected = "synthetic" if item.observation_type == "synthetic_ignition" else "observed"
        if (
            item.provenance != expected or source.provenance != expected
            or (expected == "synthetic" and inputs.scenario_type != "synthetic")
        ):
            raise ObservationProvenanceError("Observation, source, and scenario provenance are incompatible.")
        if item.source_id not in source_bounds:
            source_bounds[item.source_id] = _source_coverage(source, reference_time)
        timings.append(_observation_timing(item, source, reference_time))
        validate_observation_geometry(item, bounds, source_bounds[item.source_id])

    if initial.observation_type in ("burned_area", "thermal_anomaly"):
        raise InsufficientSpreadSeeds("The selected observation supplies no confirmed evidence for spread initialization.")
    synthetic = inputs.scenario_type == "synthetic"
    if synthetic:
        if initial.observation_type != "synthetic_ignition":
            raise InvalidInitialObservation("Synthetic experiments require a selected synthetic ignition.")
        seeds = (initial,)
    else:
        seeds = tuple(
            item for item in observations if item.observation_type == "active_fire"
            and item.source_id == initial.source_id and item.observed_at == initial.observed_at
        )
    if not seeds:
        raise InsufficientSpreadSeeds("No eligible observations support spread initialization.")

    burned = tuple(item.model_copy(deep=True) for item in observations if item.observation_type == "burned_area")
    thermal = tuple(item.model_copy(deep=True) for item in observations if item.observation_type == "thermal_anomaly")
    geometries = tuple(item.geometry.model_copy(deep=True) for item in seeds)
    coverages = tuple(SourceCoverage(source_id, source_bounds[source_id]) for source_id in sorted(source_bounds))
    limitations = [
        "Source bounds describe declared coverage. Undetected fire and spatial gaps remain possible.",
    ]
    if synthetic:
        limitations.append("The selected ignition is a fictional input for this synthetic experiment.")
    else:
        limitations.append(
            "Active fire geometries describe evidence at acquisition. Ignition location, active perimeter at the "
            "reference time, and fire evolution between those times remain unresolved."
        )
    if burned:
        limitations.append("Burned areas record prior impact. Their present fire and road-access conditions require separate evidence.")
    if thermal:
        limitations.append("Thermal anomalies are unconfirmed heat signals and supply no independent spread seeds.")
    limitations.extend(
        f"[{coverage.source_id}] {limitation}"
        for coverage in coverages for limitation in sources[coverage.source_id].limitations
    )

    return DetectionResult(
        initial_hazard=geometries, spread_seeds=geometries, burned_observations=burned,
        bounds=bounds, source_ids=(initial.source_id,), provenance=initial.provenance, limitations=tuple(limitations),
        seed_observation_ids=tuple(item.observation_id for item in seeds), observation_timings=tuple(timings),
        thermal_anomalies=thermal, source_coverages=coverages,
    )
