import hashlib
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    BaseModel, BeforeValidator, Field, StringConstraints, WithJsonSchema, field_validator, model_validator,
)
from pydantic.json_schema import SkipJsonSchema
from rfc3339_validator import validate_rfc3339

from app.geodata.models import EntityId, HazardInputs, Observation, Point, SourceMetadata, Text, UtcTime, Wind
from app.scenarios import Destination, ScenarioDefinition


MAX_HORIZON_S = 86_400
MAX_FRAMES = 289


def _check_utc(value: object) -> object:
    if not isinstance(value, datetime) and (
        not isinstance(value, str) or not value.endswith("Z") or not validate_rfc3339(value)
    ):
        raise ValueError("Use an RFC 3339 UTC timestamp ending in Z.")
    return value


RequestTime = Annotated[
    UtcTime, BeforeValidator(_check_utc),
    WithJsonSchema({"type": "string", "format": "date-time", "pattern": "Z$"}, mode="validation"),
]
PositiveSeconds = Annotated[int, Field(strict=True, gt=0)]


class CatalogObservation(BaseModel, extra="forbid"):
    kind: Literal["catalog_observation"]
    source_id: EntityId
    observation_id: EntityId


class SyntheticIgnition(BaseModel, extra="forbid"):
    kind: Literal["synthetic_ignition"]
    position: Point
    observed_at: RequestTime

    @field_validator("position", mode="before")
    @classmethod
    def numeric_coordinates(cls, value: object) -> object:
        if isinstance(value, dict):
            coordinates = value.get("coordinates")
            if not isinstance(coordinates, (list, tuple)) or any(type(item) not in (float, int) for item in coordinates):
                raise ValueError("Point coordinates must be numbers.")
        return value


class DemoWeatherOverride(BaseModel, extra="forbid"):
    demonstration_only: Literal[True]
    wind_speed_m_s: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
    wind_from_deg: Annotated[float, Field(strict=True, ge=0, lt=360, allow_inf_nan=False)]

    @field_validator("demonstration_only", mode="before")
    @classmethod
    def require_true(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Weather overrides must be demonstration only.")
        return value


class StartForecast(BaseModel, extra="forbid"):
    initial_observation: Annotated[CatalogObservation | SyntheticIgnition, Field(discriminator="kind")]
    forecast_reference_time: RequestTime
    forecast_horizon_s: PositiveSeconds
    forecast_step_s: PositiveSeconds
    demo_weather_override: DemoWeatherOverride | SkipJsonSchema[None] = None

    @field_validator("demo_weather_override", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit the weather override if it is unused.")
        return value

    @model_validator(mode="after")
    def check_grid(self) -> "StartForecast":
        horizon, step = self.forecast_horizon_s, self.forecast_step_s
        if horizon % step:
            raise ValueError("The horizon must be divisible by the frame step.")
        if horizon > MAX_HORIZON_S or horizon // step + 1 > MAX_FRAMES:
            raise ValueError("The horizon or frame count exceeds the forecast limit.")
        try:
            self.forecast_reference_time + timedelta(seconds=horizon)
        except OverflowError as error:
            raise ValueError("The forecast end time is out of range.") from error
        return self


class ForecastAccepted(BaseModel):
    forecast_id: EntityId
    status: Literal["pending"]


class ErrorDetail(BaseModel):
    code: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
    message: Text


class ForecastState(BaseModel, extra="forbid"):
    forecast_id: EntityId
    incident_id: EntityId
    created_at: UtcTime


class ForecastInProgress(ForecastState):
    status: Literal["pending", "running"]


class ForecastCompleted(ForecastState):
    status: Literal["completed"]
    manifest_url: Annotated[str, StringConstraints(pattern=r"^/data/forecasts/[A-Za-z0-9_-]+/manifest\.json$")]


class ForecastFailed(ForecastState):
    status: Literal["failed"]
    error: ErrorDetail


ForecastStatus = Annotated[ForecastInProgress | ForecastCompleted | ForecastFailed, Field(discriminator="status")]


class ForecastSnapshot(BaseModel):
    inputs: HazardInputs
    initial: Observation
    destinations: tuple[Destination, ...]
    raster_hashes: dict[str, str]
    evacuation_preview_margin_s: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def check_initial_observation(self) -> "ForecastSnapshot":
        if self.initial not in self.inputs.observations:
            raise ValueError("The initial observation must be part of the validated snapshot.")
        return self

    def check_rasters(self) -> None:
        if self.raster_hashes != _raster_hashes(self.inputs):
            raise ValueError("A file referenced by the input snapshot has changed.")


def experiment_observations(observations: list[Observation] | tuple[Observation, ...], initial: Observation) -> tuple[Observation, ...]:
    """Keep only the selected synthetic ignition in the experiment."""
    return tuple(item for item in observations if item.observation_type != "synthetic_ignition" or item == initial)


def _raster_hashes(inputs: HazardInputs) -> dict[str, str]:
    hashes = {}
    for role, layer in (("terrain", inputs.terrain), ("land_cover", inputs.land_cover)):
        if layer is not None:
            with layer.path.open("rb") as file:
                hashes[role] = hashlib.file_digest(file, "sha256").hexdigest()
    return hashes


def _demo_source(source_id: str, name: str, time: datetime, inputs: HazardInputs) -> SourceMetadata:
    return SourceMetadata(
        source_id=source_id, name=name, provenance="synthetic", dataset_reference=source_id,
        observed_at=time, available_at=time, coverage=inputs.bounds, crs="OGC:CRS84",
        attribution="WHICH WAY demonstration input",
    )


def make_snapshot(scenario: ScenarioDefinition, request: StartForecast, forecast_id: str) -> ForecastSnapshot:
    original = scenario.inputs
    cutoff = request.forecast_reference_time
    ignition = request.initial_observation
    override = request.demo_weather_override
    if original.scenario_type != "synthetic" and (isinstance(ignition, SyntheticIgnition) or override is not None):
        raise ValueError("Synthetic ignition and weather overrides require a synthetic scenario.")

    sources = list(original.sources)
    observations = list(original.observations)
    if isinstance(ignition, CatalogObservation):
        initial = next(
            (item for item in observations if item.observation_id == ignition.observation_id
             and item.source_id == ignition.source_id), None,
        )
        if initial is None:
            raise ValueError("The observation does not belong to that source and scenario.")
    else:
        source = _demo_source(f"{forecast_id}_ignition", "Synthetic ignition", ignition.observed_at, original)
        sources.append(source)
        initial = Observation(
            observation_id=source.source_id, source_id=source.source_id, geometry=ignition.position,
            observed_at=ignition.observed_at, received_at=ignition.observed_at,
            observation_type="synthetic_ignition", provenance="synthetic",
        )
        observations.append(initial)

    wind = original.wind
    if override is not None:
        source = _demo_source(f"{forecast_id}_wind", "Synthetic wind override", cutoff, original)
        sources.append(source)
        wind = Wind(
            source_id=source.source_id, valid_at=cutoff,
            wind_speed_m_s=override.wind_speed_m_s, wind_from_deg=override.wind_from_deg,
        )
    elif wind.valid_at != cutoff:
        raise ValueError("The prepared wind sample must be valid at the forecast reference time.")

    inputs = HazardInputs.model_validate({
        **original.model_dump(), "forecast_reference_time": cutoff,
        "observations": [item.model_dump() for item in experiment_observations(observations, initial)],
        "sources": [source.model_dump() for source in sources], "wind": wind.model_dump(),
    })
    return ForecastSnapshot(
        inputs=inputs, initial=initial.model_copy(deep=True),
        destinations=tuple(item.model_copy(deep=True) for item in scenario.evacuation_points),
        raster_hashes=_raster_hashes(inputs),
    )
