from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from app.geodata.models import Bounds, HazardInputs, MultiPolygon, Observation, ObservationGeometry, Polygon, RoadNetwork
from app.scenarios import Destination


class DetectionError(ValueError):
    """Expected detection failure with a fixed code and a message safe for publication."""

    code = "detection_failed"
    public_message = "Detection could not complete."


@dataclass(frozen=True)
class ForecastConfig:
    reference_time: datetime
    horizon_s: int
    step_s: int


@dataclass(frozen=True)
class ObservationTiming:
    observation_id: str
    source_id: str
    observed_at: datetime
    received_at: datetime
    observation_age_s: float
    availability_latency_s: float
    availability_lag_s: float


@dataclass(frozen=True)
class SourceCoverage:
    source_id: str
    bounds: Bounds


@dataclass(frozen=True)
class DetectionResult:
    """Initialization evidence at acquisition, with scenario bounds and separate source coverage."""

    initial_hazard: tuple[ObservationGeometry, ...]
    spread_seeds: tuple[ObservationGeometry, ...]
    burned_observations: tuple[Observation, ...]
    bounds: Bounds
    source_ids: tuple[str, ...]
    provenance: Literal["observed", "synthetic"]
    limitations: tuple[str, ...] = ()
    seed_observation_ids: tuple[str, ...] = ()
    observation_timings: tuple[ObservationTiming, ...] = ()
    thermal_anomalies: tuple[Observation, ...] = ()
    source_coverages: tuple[SourceCoverage, ...] = ()


@dataclass(frozen=True)
class ModeledArrival:
    offset_s: float


Arrival = ModeledArrival | Literal["no_arrival_within_horizon", "insufficient_data"]


class ArrivalField(Protocol):
    def sample(self, x_m: float, y_m: float) -> Arrival:
        """Evaluate a projected coordinate in the result's metric CRS."""
        ...


@dataclass(frozen=True)
class HazardFrame:
    offset_s: int
    geometry: Polygon | MultiPolygon


@dataclass(frozen=True)
class ForecastResult:
    arrival_field: ArrivalField
    metric_crs: str
    bounds: Bounds
    reference_time: datetime
    horizon_s: int
    model_name: str
    model_version: str
    frames: tuple[HazardFrame, ...]
    provenance: Literal["modeled", "synthetic"]
    limitations: tuple[str, ...] = ()


@dataclass(frozen=True)
class RoadClockEdge:
    edge_id: str
    availability_status: Literal[
        "already_affected", "predicted_affected", "not_affected_within_horizon", "unknown"
    ]
    hazard_arrival_time: datetime | None
    seconds_to_hazard: int | None


@dataclass(frozen=True)
class EvacuationDeadline:
    node_id: str
    status: Literal["deadline_known", "no_route", "insufficient_data"]
    latest_departure: datetime | None


@dataclass(frozen=True)
class NetworkAnalytics:
    evaluation_time: datetime
    reachable: int
    no_route: int
    insufficient_data: int


@dataclass(frozen=True)
class PlannerResult:
    """Road Clock keyed to the input graph, which supplies geometry and traversal costs."""

    road_clock: tuple[RoadClockEdge, ...]
    provenance: Literal["modeled", "synthetic"]
    limitations: tuple[str, ...] = ()
    deadlines: tuple[EvacuationDeadline, ...] = ()
    analytics: NetworkAnalytics | None = None


class DetectionEngine(Protocol):
    def __call__(self, inputs: HazardInputs, initial: Observation, reference_time: datetime, /) -> DetectionResult: ...


class ForecastEngine(Protocol):
    def __call__(self, detection: DetectionResult, inputs: HazardInputs, config: ForecastConfig, /) -> ForecastResult: ...


class PlannerEngine(Protocol):
    def __call__(
        self, forecast: ForecastResult, roads: RoadNetwork, destinations: tuple[Destination, ...],
        config: ForecastConfig, /,
    ) -> PlannerResult: ...


@dataclass(frozen=True)
class Engines:
    detection: DetectionEngine | None = None
    forecast: ForecastEngine | None = None
    planner: PlannerEngine | None = None
