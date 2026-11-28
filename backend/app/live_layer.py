"""Public map layer of NASA FIRMS near-real-time thermal anomalies for a bounding box.

The layer shows what the provider files contain. It never claims that an area is free of fire: an empty feature list
only means that no hotspot was reported in the available files, which may miss clouded, small or unobserved fires.
The request carries a map viewport only, never a user position, and the provider never receives the viewport.
"""

from datetime import datetime
from math import isfinite
from typing import Literal

from pydantic import BaseModel

from app.geodata.models import EntityId, Point, Text, UtcTime
from app.live_fires import FIRMS_ATTRIBUTION, FIRMS_REFERENCE, Hotspot, SourceSnapshot
from app.location import MAX_FUTURE_SKEW, MAX_OBSERVATION_AGE, LiveSource


MAX_FEATURES = 3000
MAX_SPAN_DEG = 30.0

LiveFiresStatus = Literal["available", "unavailable"]
LiveFiresReason = Literal["live_observations_disabled", "provider_unavailable", "observations_stale"]
BBox = tuple[float, float, float, float]


class LiveFireProperties(BaseModel):
    source_id: EntityId
    observed_at: UtcTime
    confidence: Literal["low", "nominal", "high"]
    frp_mw: float | None


class LiveFireFeature(BaseModel):
    type: Literal["Feature"]
    geometry: Point
    properties: LiveFireProperties


class LiveFireCollection(BaseModel):
    type: Literal["FeatureCollection"]
    features: tuple[LiveFireFeature, ...]


class LiveFires(BaseModel):
    status: LiveFiresStatus
    reason: LiveFiresReason | None
    provider: Literal["nasa_firms"]
    attribution: Text
    sources: tuple[LiveSource, ...]
    latest_observation_at: UtcTime | None
    max_observation_age_s: int
    count: int
    truncated: bool
    features: LiveFireCollection


def parse_bbox(text: str) -> BBox:
    """Parse W,S,E,N in degrees. The box may not cross the antimeridian and may span at most MAX_SPAN_DEG."""
    parts = text.split(",")
    if len(parts) != 4:
        raise ValueError("The bbox requires four comma-separated numbers: W,S,E,N.")
    try:
        west, south, east, north = (float(part) for part in parts)
    except ValueError as error:
        raise ValueError("The bbox requires four comma-separated numbers: W,S,E,N.") from error
    if not all(isfinite(value) for value in (west, south, east, north)):
        raise ValueError("The bbox values must be finite numbers.")
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("The bbox requires W < E within -180..180 and S < N within -90..90.")
    if east - west > MAX_SPAN_DEG or north - south > MAX_SPAN_DEG:
        raise ValueError(f"The bbox may span at most {MAX_SPAN_DEG:g} degrees on each side.")
    return west, south, east, north


def _feature(item: Hotspot) -> LiveFireFeature:
    return LiveFireFeature(
        type="Feature", geometry=Point(type="Point", coordinates=(item.longitude, item.latitude)),
        properties=LiveFireProperties(
            source_id=item.source_id, observed_at=item.observed_at, confidence=item.confidence, frp_mw=item.frp_mw,
        ),
    )


def _sources(snapshots: tuple[SourceSnapshot, ...]) -> tuple[LiveSource, ...]:
    return tuple(LiveSource(
        source_id=snapshot.source_id, name=snapshot.name, status=snapshot.state, updated_at=snapshot.updated_at,
        dataset_reference=FIRMS_REFERENCE,
    ) for snapshot in snapshots)


def _empty(status: LiveFiresStatus, reason: LiveFiresReason | None, sources=()) -> LiveFires:
    return LiveFires(
        status=status, reason=reason, provider="nasa_firms", attribution=FIRMS_ATTRIBUTION, sources=sources,
        latest_observation_at=None, max_observation_age_s=int(MAX_OBSERVATION_AGE.total_seconds()), count=0,
        truncated=False, features=LiveFireCollection(type="FeatureCollection", features=()),
    )


def disabled_layer() -> LiveFires:
    return _empty("unavailable", "live_observations_disabled")


def failed_layer() -> LiveFires:
    return _empty("unavailable", "provider_unavailable")


def live_layer(snapshots: tuple[SourceSnapshot, ...], bbox: BBox, now: datetime) -> LiveFires:
    """Hotspots of current and stale sources inside bbox and observed within MAX_OBSERVATION_AGE, newest first.

    available with reason null: at least one source is current.
    available with reason observations_stale: no source is current, but stale files still hold recent hotspots;
    each source keeps its status so the client can mark the layer as out of date.
    count is the number of matching hotspots; features holds at most MAX_FEATURES of them and truncated tells.
    unavailable with reason provider_unavailable: every source failed. No features are returned.
    """
    sources = _sources(snapshots)
    states = {snapshot.state for snapshot in snapshots}
    if "current" in states:
        status, reason = "available", None
    elif "stale" in states:
        status, reason = "available", "observations_stale"
    else:
        return _empty("unavailable", "provider_unavailable", sources)
    west, south, east, north = bbox
    oldest, newest = now - MAX_OBSERVATION_AGE, now + MAX_FUTURE_SKEW
    found = [
        item for snapshot in snapshots if snapshot.state != "failed" for item in snapshot.hotspots
        if west <= item.longitude <= east and south <= item.latitude <= north
        and oldest <= item.observed_at <= newest
    ]
    found.sort(key=lambda item: (item.observed_at, item.source_id, item.longitude, item.latitude), reverse=True)
    selected = found[:MAX_FEATURES]
    return LiveFires(
        status=status, reason=reason, provider="nasa_firms", attribution=FIRMS_ATTRIBUTION, sources=sources,
        latest_observation_at=found[0].observed_at if found else None,
        max_observation_age_s=int(MAX_OBSERVATION_AGE.total_seconds()), count=len(found),
        truncated=len(found) > MAX_FEATURES,
        features=LiveFireCollection(type="FeatureCollection", features=tuple(_feature(item) for item in selected)),
    )

