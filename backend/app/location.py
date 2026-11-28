"""Location assessment from live satellite fire observations and active current-incident forecasts.

The search radius bounds the observation search. It is not a hazard zone and not a safety guarantee.
User positions are used in memory only. They are never stored or logged.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import cos, radians
from typing import Annotated, Literal

from pydantic import BaseModel, Field
from pyproj import Geod
from shapely import affinity
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import shape

from app.forecasts.models import RequestTime
from app.geodata.models import Bounds, EntityId, Latitude, Longitude, Point, Text, UtcTime, contains
from app.live_fires import FIRMS_ATTRIBUTION, FIRMS_REFERENCE, Hotspot, SourceSnapshot


GEOD = Geod(ellps="WGS84")
# Inside the union of the FIRMS Europe and Russia_Asia regional files. FIRMS does not publish region extents,
# so the box follows detections observed in both 7-day files on 2026-11-28 (Europe lon -21.8..35, lat 34.2..71.3;
# Russia_Asia lon 26..161, lat 9..71.3) with margins.
SERVICE_BOUNDS: Bounds = (-10.0, 34.5, 45.0, 71.0)
MAX_OBSERVATION_AGE = timedelta(hours=24)
MAX_POSITION_AGE = timedelta(minutes=15)
MAX_FUTURE_SKEW = timedelta(minutes=5)
MAX_ACCURACY_M = 5000.0
MAX_RESULTS = 10

AssessmentStatus = Literal["active_hazard", "nearby_observations", "no_known_hazards", "insufficient_coverage", "unavailable"]
AssessmentReason = Literal[
    "position_too_uncertain", "position_stale", "outside_coverage", "observations_stale",
    "coverage_unverified", "provider_unavailable", "live_observations_disabled", "assessment_failed",
]

LIMITATIONS = (
    "Experimental decision-support prototype. It is not an emergency alerting or evacuation safety system.",
    "A satellite thermal anomaly is not a confirmed wildfire and does not confirm a threat at this position.",
    "Clouds, smoke, overpass timing and small or short-lived fires can prevent detection.",
    "No hotspots in the available data does not confirm that the area was observed or that no hazard exists.",
    "The search radius limits the observation search. It is not a hazard zone or a safe distance.",
    "Follow official emergency instructions.",
)


class AssessmentPosition(Point):
    coordinates: tuple[Annotated[Longitude, Field(strict=True)], Annotated[Latitude, Field(strict=True)]]


class LocationAssessmentRequest(BaseModel, extra="forbid"):
    position: AssessmentPosition
    source: Literal["geolocation", "manual"]
    accuracy_m: Annotated[float, Field(strict=True, ge=0, le=1_000_000, allow_inf_nan=False)] | None = None
    observed_at: RequestTime | None = None


class LiveSource(BaseModel):
    source_id: EntityId
    name: Text
    status: Literal["current", "stale", "failed"]
    updated_at: UtcTime | None
    dataset_reference: Text


class ObservationData(BaseModel):
    provider: Literal["nasa_firms"]
    sources: tuple[LiveSource, ...]
    max_observation_age_s: int
    latest_observation_at: UtcTime | None
    attribution: Text


class NearbyObservation(BaseModel):
    observation_id: EntityId
    observation_type: Literal["thermal_anomaly"]
    provenance: Literal["observed"]
    source_id: EntityId
    position: Point
    observed_at: UtcTime
    distance_m: float
    confidence: Literal["low", "nominal", "high"]
    frp_mw: float | None


class LocationAssessment(BaseModel):
    status: AssessmentStatus
    reason: AssessmentReason | None
    assessed_at: UtcTime
    position_source: Literal["geolocation", "manual"]
    search_radius_m: float
    effective_search_radius_m: float
    observation_data: ObservationData | None
    observation_count: int
    observations: tuple[NearbyObservation, ...]
    incident_id: EntityId | None
    forecast_id: EntityId | None
    first_hazard_at: UtcTime | None
    limitations: tuple[Text, ...]


@dataclass(frozen=True)
class HazardMatch:
    incident_id: str
    forecast_id: str
    first_hazard_at: datetime


def check_request_time(command: LocationAssessmentRequest, now: datetime) -> None:
    if command.observed_at is not None and command.observed_at > now + MAX_FUTURE_SKEW:
        raise ValueError("The position time lies in the future.")


def uncertainty_m(command: LocationAssessmentRequest) -> float:
    """Position uncertainty used for spatial matching, capped so that a coarse fix cannot match distant hazards."""
    return min(command.accuracy_m or 0.0, MAX_ACCURACY_M)


def position_problem(command: LocationAssessmentRequest, now: datetime) -> AssessmentReason | None:
    if not contains(SERVICE_BOUNDS, command.position.coordinates):
        return "outside_coverage"
    if command.source == "manual":
        return None
    if command.accuracy_m is None or command.accuracy_m > MAX_ACCURACY_M:
        return "position_too_uncertain"
    if command.observed_at is None or command.observed_at < now - MAX_POSITION_AGE:
        return "position_stale"
    return None


def _uncertainty_area(lon: float, lat: float, buffer_m: float):
    center = ShapelyPoint(lon, lat)
    if buffer_m <= 0:
        return center
    circle = center.buffer(1.0, quad_segs=16)
    return affinity.scale(circle, xfact=buffer_m / (111_320.0 * max(cos(radians(lat)), 1e-6)), yfact=buffer_m / 110_540.0)


def hazard_onset(collection: dict, lon: float, lat: float, buffer_m: float) -> datetime | None:
    """Return the earliest forecast frame whose modeled hazard intersects the position uncertainty area."""
    area = _uncertainty_area(lon, lat, buffer_m)
    onset = None
    for feature in collection.get("features", ()):
        properties = feature.get("properties") or {}
        if properties.get("offset_s") is None or "valid_at" not in properties:
            continue
        if shape(feature["geometry"]).intersects(area):
            valid_at = datetime.fromisoformat(properties["valid_at"].replace("Z", "+00:00"))
            onset = valid_at if onset is None or valid_at < onset else onset
    return onset


def _observation_id(hotspot: Hotspot) -> str:
    key = f"{hotspot.source_id}|{hotspot.longitude}|{hotspot.latitude}|{hotspot.observed_at.isoformat()}"
    return "obs_" + hashlib.sha256(key.encode()).hexdigest()[:20]


def nearby(hotspots: list[Hotspot], lon: float, lat: float, radius_m: float, now: datetime) -> list[NearbyObservation]:
    margin_lat = radius_m / 110_000.0 + 0.01
    margin_lon = radius_m / (110_000.0 * max(cos(radians(lat)), 0.01)) + 0.01
    found = []
    for item in hotspots:
        if not (now - MAX_OBSERVATION_AGE <= item.observed_at <= now + MAX_FUTURE_SKEW):
            continue
        if abs(item.latitude - lat) > margin_lat or abs(item.longitude - lon) > margin_lon:
            continue
        _, _, distance = GEOD.inv(lon, lat, item.longitude, item.latitude)
        if distance <= radius_m:
            found.append(NearbyObservation(
                observation_id=_observation_id(item), observation_type="thermal_anomaly", provenance="observed",
                source_id=item.source_id, position=Point(type="Point", coordinates=(item.longitude, item.latitude)),
                observed_at=item.observed_at, distance_m=round(distance, 1), confidence=item.confidence,
                frp_mw=item.frp_mw,
            ))
    return sorted(found, key=lambda observation: (observation.distance_m, observation.observed_at))


def observation_data(snapshots: tuple[SourceSnapshot, ...]) -> ObservationData:
    current = [item for snapshot in snapshots if snapshot.state == "current" for item in snapshot.hotspots]
    return ObservationData(
        provider="nasa_firms",
        sources=tuple(LiveSource(
            source_id=snapshot.source_id, name=snapshot.name, status=snapshot.state, updated_at=snapshot.updated_at,
            dataset_reference=FIRMS_REFERENCE,
        ) for snapshot in snapshots),
        max_observation_age_s=int(MAX_OBSERVATION_AGE.total_seconds()),
        latest_observation_at=max((item.observed_at for item in current), default=None),
        attribution=FIRMS_ATTRIBUTION,
    )


def assess(
    command: LocationAssessmentRequest, now: datetime, radius_m: float, *,
    hazard: HazardMatch | None, snapshots: tuple[SourceSnapshot, ...] | None, hazard_check_failed: bool = False,
) -> LocationAssessment:
    """Combine the hazard match and live observations. Missing evidence never becomes a no-hazard result."""
    buffer_m = uncertainty_m(command)
    effective = radius_m + buffer_m
    lon, lat = command.position.coordinates
    base = {
        "assessed_at": now, "position_source": command.source, "search_radius_m": radius_m,
        "effective_search_radius_m": effective, "observation_data": None, "observation_count": 0,
        "observations": (), "incident_id": None, "forecast_id": None, "first_hazard_at": None,
        "limitations": LIMITATIONS, "reason": None,
    }
    found: list[NearbyObservation] = []
    if snapshots is not None:
        base["observation_data"] = observation_data(snapshots)
        current = [item for snapshot in snapshots if snapshot.state == "current" for item in snapshot.hotspots]
        found = nearby(current, lon, lat, effective, now)
        base["observation_count"] = len(found)
        base["observations"] = tuple(found[:MAX_RESULTS])

    if hazard is not None:
        return LocationAssessment(
            **{**base, "status": "active_hazard", "incident_id": hazard.incident_id,
               "forecast_id": hazard.forecast_id, "first_hazard_at": hazard.first_hazard_at},
        )
    problem = position_problem(command, now)
    if found and problem != "outside_coverage":
        return LocationAssessment(**{**base, "status": "nearby_observations"})
    if problem is not None:
        return LocationAssessment(**{**base, "status": "insufficient_coverage", "reason": problem})
    if hazard_check_failed:
        return LocationAssessment(**{**base, "status": "unavailable", "reason": "assessment_failed"})
    if snapshots is None:
        return LocationAssessment(**{**base, "status": "unavailable", "reason": "live_observations_disabled"})
    states = {snapshot.state for snapshot in snapshots}
    if "current" in states:
        # A fresh regional file does not prove that a recent overpass observed this search area. FIRMS files carry
        # no per-area coverage, so the adapter never confirms absence of hazards. no_known_hazards stays reserved
        # for a future source with independently confirmed coverage.
        return LocationAssessment(**{**base, "status": "insufficient_coverage", "reason": "coverage_unverified"})
    if "stale" in states:
        return LocationAssessment(**{**base, "status": "insufficient_coverage", "reason": "observations_stale"})
    return LocationAssessment(**{**base, "status": "unavailable", "reason": "provider_unavailable"})


def failed_assessment(command: LocationAssessmentRequest, now: datetime, radius_m: float) -> LocationAssessment:
    return LocationAssessment(
        status="unavailable", reason="assessment_failed", assessed_at=now, position_source=command.source,
        search_radius_m=radius_m, effective_search_radius_m=radius_m + uncertainty_m(command),
        observation_data=None, observation_count=0, observations=(), incident_id=None, forecast_id=None,
        first_hazard_at=None, limitations=LIMITATIONS,
    )
