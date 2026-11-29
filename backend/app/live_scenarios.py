"""Build a `current` scenario on demand from a live NASA FIRMS detection.

The operator picks a point near a reported hotspot. The builder takes the current FIRMS hotspots near it, a compact
area around them, OpenStreetMap roads and footways (driving and walking modes) and real places from the Overpass API, and the current 10 m wind from
the Open-Meteo forecast API. Every gap between those inputs and a verified fire model is a stated assumption.

Timing: all downloads happen first. The forecast reference time is the build time (whole seconds), so every
observation and source was received before the cutoff. The wind is the Open-Meteo "current" value (15-minute step)
applied at that reference time, which is recorded as an assumption.
"""

import hashlib
import json
import logging
import math
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field

from app.geodata import overpass
from app.geodata.models import Latitude, Longitude, RoadNetwork, RoadNode
from app.live_fires import FIRMS_ATTRIBUTION, FIRMS_REFERENCE, Hotspot, SourceSnapshot
from app.scenarios import LIVE_DIRECTORY, LIVE_PREFIX, ScenarioDefinition


logger = logging.getLogger(__name__)

# Public Overpass instances are often saturated; a second instance is tried when the first fails.
OVERPASS_URLS = tuple(os.environ.get(
    "WHICH_WAY_OVERPASS_URLS", "https://overpass.openstreetmap.fr/api/interpreter,https://overpass-api.de/api/interpreter",
).split(","))
OPEN_METEO_URL = os.environ.get("WHICH_WAY_OPEN_METEO_URL", "https://api.open-meteo.com/v1/forecast")
USER_AGENT = "which-way-prototype/0.1 live scenario"
TIMEOUT_S = 20.0
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
SEARCH_RADIUS_M = 5000.0
CLUSTER_RADIUS_M = 4000.0
MAX_CLUSTER = 200
HALF_SIDE_M = 8000.0
# Live guidance widens the area to include the requester's point with this margin, up to MAX_SIDE_M per side.
INCLUDE_MARGIN_M = 3000.0
# The included point's box snaps outward to this grid (about 2 km) so public bounds do not reveal the exact point.
INCLUDE_GRID_DEG = 0.02
MAX_SIDE_M = 40000.0
MAX_GRID_SIDE_CELLS = 240
MAX_OBSERVATION_AGE = timedelta(hours=24)
MAX_EDGES = 5000
# Progressively drop minor road classes when a dense area exceeds the edge budget (driving edges).
HIGHWAY_TIERS = (
    overpass.DRIVING_HIGHWAYS,
    tuple(item for item in overpass.DRIVING_HIGHWAYS if item not in ("service", "living_street")),
    tuple(item for item in overpass.DRIVING_HIGHWAYS if item not in ("service", "living_street", "residential")),
    tuple(item for item in overpass.DRIVING_HIGHWAYS if item not in ("service", "living_street", "residential", "unclassified")),
)
# Separate budget for walking-only edges of pedestrian ways (footways, paths, tracks ...). Unpaved paths and tracks
# go first, then every pedestrian-only way; car roads always stay walkable. Walking-only reverse edges of one-way
# car roads share the car geometry (no extra Road Clock work) and are not counted.
MAX_PEDESTRIAN_EDGES = 3000
PEDESTRIAN_TIERS = (
    overpass.osm.PEDESTRIAN_HIGHWAYS,
    tuple(item for item in overpass.osm.PEDESTRIAN_HIGHWAYS if item not in ("path", "track", "bridleway")),
    (),
)
PLACE_RANK = {"city": 0, "town": 1, "village": 2}
MIN_DESTINATION_DISTANCE_M = 3000.0
# Destinations are preferred at least this far from every detection, upwind or across the wind.
PREFERRED_DESTINATION_DISTANCE_M = 4500.0
# Places within this angle of the downwind direction lie in the fire's likely path; closer than
# DOWNWIND_EXCLUSION_M to a detection they are never offered.
DOWNWIND_SECTOR_DEG = 60.0
CROSSWIND_LIMIT_DEG = 90.0
DOWNWIND_EXCLUSION_M = 10000.0
CALM_WIND_M_S = 0.5
MAX_SNAP_M = 1500.0
MAX_DESTINATIONS = 4
MAX_STARTS = 3
START_RANGE_M = (800.0, 3000.0)
MAX_LIVE_SCENARIOS = 100
# A live scenario this young is never pruned: its incident may still be waiting for or running its forecast.
PRUNE_MIN_AGE = timedelta(hours=1)
# A download is not started with less time than this left in the caller's budget.
MIN_FETCH_S = 1.0
READ_BYTES = 64 * 1024
FRAME_CELL_SIZE_M = 100.0
# Same literature-based assumption as the bundled EMSR435 replay (see scripts/build_emsr435.py).
SPREAD_RATES = {"head_m_s": 0.4, "back_m_s": 0.02, "transverse_m_s": 0.08}
SPREAD_BASIS = (
    "ASSUMPTION: the same literature order-of-magnitude rates as the EMSR435 replay (cured grass and pine litter at "
    "about 2.6 m/s wind; CSIRO grassland model, Cheney et al. 1998; Polesie surface-fire rates). Not calibrated for "
    "this fire, its fuel, season or the current wind."
)
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

Fetch = Callable[[str, bytes | None, float], bytes]


class LiveScenarioError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class LivePosition(BaseModel, extra="forbid"):
    type: Literal["Point"]
    coordinates: tuple[Annotated[Longitude, Field(strict=True)], Annotated[Latitude, Field(strict=True)]]


class CreateLiveScenario(BaseModel, extra="forbid"):
    position: LivePosition


def live_scenario_limit() -> int:
    """Live scenarios kept on this server (WHICH_WAY_LIVE_SCENARIO_LIMIT, default 100). Older ones are pruned."""
    value = int(os.environ.get("WHICH_WAY_LIVE_SCENARIO_LIMIT", str(MAX_LIVE_SCENARIOS)))
    if not 1 <= value <= 10000:
        raise ValueError("WHICH_WAY_LIVE_SCENARIO_LIMIT requires 1 to 10000 scenarios.")
    return value


def _monotonic() -> float:
    return time.monotonic()


def _socket_timeout(response, seconds: float) -> None:
    """Shrink the socket timeout of an open urllib response to the time left (best effort)."""
    sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
    if sock is not None:
        sock.settimeout(seconds)


def http_fetch(url: str, data: bytes | None, timeout_s: float) -> bytes:
    """GET (data None) or form POST that finishes within timeout_s overall.

    Each read waits at most the time left (socket timeout) and returns what has arrived, so a slow trickle cannot
    run past the deadline by a whole large chunk.
    """
    deadline = _monotonic() + timeout_s
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    chunks, size = [], 0
    with urlopen(Request(url, data=data, headers=headers), timeout=timeout_s) as response:  # noqa: S310 - fixed URLs
        while True:
            remaining = deadline - _monotonic()
            if remaining <= 0:
                raise TimeoutError("The provider download exceeded its deadline.")
            _socket_timeout(response, remaining)
            chunk = response.read1(READ_BYTES)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise ValueError("The provider response exceeds the size limit.")
            chunks.append(chunk)
    return b"".join(chunks)


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[1] + b[1]) / 2)
    dx = (b[0] - a[0]) * 111_320.0 * math.cos(lat)
    dy = (b[1] - a[1]) * 110_574.0
    return math.hypot(dx, dy)


def _bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[1] + b[1]) / 2)
    return math.degrees(math.atan2((b[0] - a[0]) * math.cos(lat), b[1] - a[1])) % 360


def _angle(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _seconds(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(microsecond=0)


@dataclass(frozen=True)
class Selection:
    anchor: Hotspot
    cluster: tuple[tuple[Hotspot, SourceSnapshot], ...]


def select_hotspots(
    snapshots: tuple[SourceSnapshot, ...], position: tuple[float, float], now: datetime, radius_m: float = SEARCH_RADIUS_M,
) -> Selection:
    """Nominal or high confidence hotspots of current sources from the last 24 h around the nearest one."""
    current = [item for item in snapshots if item.state == "current"]
    if not current:
        raise LiveScenarioError(503, "live_fires_unavailable", "No current NASA FIRMS source is available.")
    eligible = [
        (spot, snapshot) for snapshot in current for spot in snapshot.hotspots
        if spot.confidence in ("nominal", "high") and now - MAX_OBSERVATION_AGE <= spot.observed_at <= snapshot.retrieved_at
    ]
    near = [(item, _metres(position, (item[0].longitude, item[0].latitude))) for item in eligible]
    near = [item for item in near if item[1] <= radius_m]
    if not near:
        raise LiveScenarioError(
            422, "no_live_hotspot",
            f"No current nominal or high confidence FIRMS detection from the last 24 h lies within {radius_m / 1000:g} km.",
        )
    anchor = min(near, key=lambda item: (item[1], -item[0][0].observed_at.timestamp()))[0][0]
    origin = (anchor.longitude, anchor.latitude)
    cluster = sorted(
        (item for item in eligible if _metres(origin, (item[0].longitude, item[0].latitude)) <= CLUSTER_RADIUS_M),
        key=lambda item: _metres(origin, (item[0].longitude, item[0].latitude)),
    )[:MAX_CLUSTER]
    return Selection(anchor, tuple(cluster))


def scenario_bounds(
    anchor: Hotspot, include: tuple[float, float] | None = None,
) -> tuple[tuple[float, float, float, float], str, bool]:
    """About 16 x 16 km around the anchor, widened to include a point with a margin, within the anchor's UTM zone.

    A widened area may span at most MAX_SIDE_M per side; a point outside the zone or hemisphere is rejected.
    """
    lon, lat = anchor.longitude, anchor.latitude
    dlat = HALF_SIDE_M / 110_574.0
    dlon = HALF_SIDE_M / (111_320.0 * max(math.cos(math.radians(lat)), 0.05))
    zone = min(int((lon + 180) // 6) + 1, 60)
    zone_west, zone_east = -180 + (zone - 1) * 6 + 0.001, -180 + zone * 6 - 0.001
    north_hemisphere = lat >= 0
    wide = (lon - dlon, lat - dlat, lon + dlon, lat + dlat)
    if include is not None:
        mlat = INCLUDE_MARGIN_M / 110_574.0
        mlon = INCLUDE_MARGIN_M / (111_320.0 * max(math.cos(math.radians(include[1])), 0.05))
        # The bounds are public (scenario list, manifest): snap the point's box outward to a coarse grid so an edge is
        # never the exact position plus the margin.
        grid = INCLUDE_GRID_DEG
        wide = (
            min(wide[0], math.floor((include[0] - mlon) / grid) * grid),
            min(wide[1], math.floor((include[1] - mlat) / grid) * grid),
            max(wide[2], math.ceil((include[0] + mlon) / grid) * grid),
            max(wide[3], math.ceil((include[1] + mlat) / grid) * grid),
        )
        width = _metres((wide[0], (wide[1] + wide[3]) / 2), (wide[2], (wide[1] + wide[3]) / 2))
        height = _metres((wide[0], wide[1]), (wide[0], wide[3]))
        if (
            max(width, height) > MAX_SIDE_M or not zone_west <= include[0] <= zone_east
            or (include[1] >= 0) != north_hemisphere
        ):
            raise LiveScenarioError(
                422, "live_area_too_large",
                f"The position and the detection do not fit one forecast area of at most {MAX_SIDE_M / 1000:g} km per side.",
            )
    west, east = max(wide[0], zone_west), min(wide[2], zone_east)
    south, north = wide[1], wide[3]
    if north_hemisphere:
        south = max(south, 0.001)
    else:
        north = min(north, -0.001)
    clamped = (west, south, east, north) != wide
    bounds = tuple(round(value, 6) for value in (west, max(south, -89.9), east, min(north, 89.9)))
    crs = f"EPSG:{(32600 if north_hemisphere else 32700) + zone}"
    return bounds, crs, clamped


def _cell_size(bounds) -> float:
    """Frame cells of FRAME_CELL_SIZE_M, coarsened in 10 m steps so the longer side has at most MAX_GRID_SIDE_CELLS."""
    west, south, east, north = bounds
    side = max(_metres((west, (south + north) / 2), (east, (south + north) / 2)), _metres((west, south), (west, north)))
    return max(FRAME_CELL_SIZE_M, math.ceil(side / MAX_GRID_SIDE_CELLS / 10) * 10)


def _inside(bounds, position, margin: float = 0.0) -> bool:
    west, south, east, north = bounds
    return west + margin <= position[0] <= east - margin and south + margin <= position[1] <= north - margin


def _unique_nodes(graph: RoadNetwork) -> list[RoadNode]:
    counts: dict[tuple[float, float], int] = {}
    for node in graph.nodes:
        counts[node.position] = counts.get(node.position, 0) + 1
    return [node for node in graph.nodes if counts[node.position] == 1]


def _spread(candidates, origin, limit: int, min_angle: float = 60.0):
    """Pick up to limit candidates (already in preference order) in different directions from origin."""
    picked = []
    for separation in (min_angle, 0.0):
        for item in candidates:
            if len(picked) >= limit:
                return picked
            if item in picked:
                continue
            bearing = _bearing(origin, item[1])
            if all(_angle(bearing, _bearing(origin, other[1])) >= separation for other in picked):
                picked.append(item)
    return picked


def destination_preference(
    origin: tuple[float, float], location: tuple[float, float], clearance_m: float,
    wind_from_deg: float, wind_speed_m_s: float,
) -> int | None:
    """Preference tier for a candidate destination (lower is better), or None when it must not be offered.

    wind_from_deg is where the wind comes from, clockwise from north, so the fire heads to wind_from_deg + 180.
    Tier 0: upwind or across the wind, 1: oblique, 2: downwind but beyond DOWNWIND_EXCLUSION_M; +3 when closer than
    PREFERRED_DESTINATION_DISTANCE_M. Calm wind ranks every direction as tier 0.
    """
    if clearance_m < MIN_DESTINATION_DISTANCE_M:
        return None
    near = 3 if clearance_m < PREFERRED_DESTINATION_DISTANCE_M else 0
    if wind_speed_m_s < CALM_WIND_M_S:
        return near
    off = _angle(_bearing(origin, location), (wind_from_deg + 180) % 360)
    if off < DOWNWIND_SECTOR_DEG:
        return None if clearance_m < DOWNWIND_EXCLUSION_M else 2 + near
    return (0 if off >= CROSSWIND_LIMIT_DEG else 1) + near


def _pedestrian_edges(edges) -> int:
    return sum(1 for edge in edges if edge.tags.get("highway") in overpass.osm.PEDESTRIAN_HIGHWAYS)


def road_graph(elements: list[dict], bounds, crs: str, source_id: str) -> tuple[RoadNetwork | None, int, int]:
    """The road graph within the edge budgets and the indices of the chosen car and pedestrian class tiers.

    Car road classes take priority: pedestrian ways are dropped (paths and tracks first) before any car class.
    Pedestrian ways only add driving edges (they split car roads at crossings), so the car tier is chosen without
    them first and the pedestrian tiers are then tried for that car tier.
    """
    last = len(PEDESTRIAN_TIERS) - 1

    def attempt(tier: int, walking_tier: int):
        edges, nodes = overpass.road_edges(elements, bounds, crs, (*HIGHWAY_TIERS[tier], *PEDESTRIAN_TIERS[walking_tier]))
        driving = sum(1 for edge in edges if "driving" in edge.modes)
        return edges, nodes, driving <= MAX_EDGES and _pedestrian_edges(edges) <= MAX_PEDESTRIAN_EDGES

    tier = 0
    for tier in range(len(HIGHWAY_TIERS)):
        edges, nodes, fits = attempt(tier, last)
        if fits:
            break
    else:
        return (overpass.road_network(edges, nodes, source_id) if edges else None), tier, last
    for walking_tier in range(last):
        richer, richer_nodes, richer_fits = attempt(tier, walking_tier)
        if richer_fits:
            return (overpass.road_network(richer, richer_nodes, source_id) if richer else None), tier, walking_tier
    return (overpass.road_network(edges, nodes, source_id) if edges else None), tier, last


def _overpass_elements(body: bytes) -> list[dict]:
    data = json.loads(body)
    # Overpass reports query timeouts and memory exhaustion in a remark next to partial results.
    if "runtime error" in str(data.get("remark", "")).lower():
        raise ValueError("Overpass returned a partial result")
    elements = data["elements"]
    if not isinstance(elements, list):
        raise TypeError("Overpass elements must be a list")
    return elements


class LiveScenarioBuilder:
    def __init__(self, fetch: Fetch = http_fetch, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.fetch = fetch
        self.clock = clock

    def _download(
        self, urls: tuple[str, ...], data: bytes | None, code: str, label: str,
        check: Callable[[bytes], object] = json.loads, deadline: float | None = None,
    ) -> tuple[bytes, str, datetime]:
        """Return the first response that passes check, trying each URL once within TIMEOUT_S and the deadline."""
        failure: Exception | None = None
        for url in urls:
            timeout = TIMEOUT_S if deadline is None else min(TIMEOUT_S, deadline - _monotonic())
            if timeout < MIN_FETCH_S:
                logger.warning("Live scenario %s download skipped: the request budget is spent", label)
                break
            try:
                body = self.fetch(url, data, timeout)
                check(body)
                return body, url, _seconds(self.clock())
            except (HTTPError, URLError, HTTPException, TimeoutError, OSError, ValueError, KeyError, TypeError) as error:
                logger.warning("Live scenario %s download failed: %s", label, type(error).__name__)
                failure = error
        raise LiveScenarioError(502, code, f"The {label} provider did not respond in time or failed.") from failure

    def build(
        self, snapshots: tuple[SourceSnapshot, ...], position: tuple[float, float], *,
        radius_m: float = SEARCH_RADIUS_M, include_position: bool = False, deadline: float | None = None,
    ) -> ScenarioDefinition:
        """Build around the detection nearest to position. include_position widens the area to cover position.

        deadline (time.monotonic) is shared by all downloads; a spent budget is the provider's unavailable code.
        """
        started = self.clock()
        selection = select_hotspots(snapshots, position, started, radius_m)
        anchor = selection.anchor
        origin = (anchor.longitude, anchor.latitude)
        bounds, crs, clamped = scenario_bounds(anchor, position if include_position else None)
        west, south, east, north = bounds
        cluster = tuple(item for item in selection.cluster if _inside(bounds, (item[0].longitude, item[0].latitude), 0.002))

        query = (
            f"[out:json][timeout:{int(TIMEOUT_S) - 2}][bbox:{south},{west},{north},{east}];"
            f'way[highway~"^({overpass.HIGHWAYS})$"];(._;>;);out body;'
            f'node[place~"^({"|".join(PLACE_RANK)})$"][name];out body;'
        )
        road_bytes, road_url, road_at = self._download(
            OVERPASS_URLS, urlencode({"data": query}).encode(), "road_data_unavailable", "OpenStreetMap Overpass",
            _overpass_elements, deadline,
        )
        elements = _overpass_elements(road_bytes)
        try:
            osm_base = str(json.loads(road_bytes).get("osm3s", {}).get("timestamp_osm_base") or "") or None
        except AttributeError:
            osm_base = None

        wind_url = OPEN_METEO_URL + "?" + urlencode({
            "latitude": round(anchor.latitude, 4), "longitude": round(anchor.longitude, 4),
            "current": "wind_speed_10m,wind_direction_10m", "wind_speed_unit": "ms", "timezone": "GMT",
        })
        wind_bytes, _, wind_at = self._download(
            (wind_url,), None, "weather_data_unavailable", "Open-Meteo weather", deadline=deadline,
        )
        try:
            weather = json.loads(wind_bytes)
            current = weather["current"]
            wind_speed = float(current["wind_speed_10m"])
            wind_from = float(current["wind_direction_10m"]) % 360
            wind_step = datetime.fromisoformat(current["time"]).replace(tzinfo=UTC)
            if not (math.isfinite(wind_speed) and wind_speed >= 0 and math.isfinite(wind_from)):
                raise ValueError("Invalid wind values")
        except (ValueError, KeyError, TypeError) as error:
            raise LiveScenarioError(502, "weather_data_unavailable", "The Open-Meteo response could not be read.") from error

        stamp = road_at.strftime("%Y%m%dT%H%M%SZ")
        road_source_id = f"osm_overpass_live_{stamp}"
        wind_source_id = f"open_meteo_live_{stamp}"
        graph, tier, walking_tier = road_graph(elements, bounds, crs, road_source_id)
        if graph is None:
            raise LiveScenarioError(422, "no_live_road_network", "OpenStreetMap has no drivable road network in this area.")

        reference = max(_seconds(self.clock()), road_at, wind_at, *(_seconds(item[1].retrieved_at) for item in cluster))
        # Places and starts snap to car graph nodes so both modes can reach them.
        driving_nodes = overpass.driving_node_ids(graph.edges)
        unique = [node for node in _unique_nodes(graph) if node.node_id in driving_nodes]
        spots = [(item[0].longitude, item[0].latitude) for item in cluster]

        def snap(position, used):
            choices = [node for node in unique if node.node_id not in used]
            node = min(choices, key=lambda item: _metres(position, item.position), default=None)
            return node, (_metres(position, node.position) if node is not None else math.inf)

        used: set[str] = set()
        places = [
            item for item in elements if item.get("type") == "node" and item.get("tags", {}).get("place") in PLACE_RANK
            and item.get("tags", {}).get("name") and _inside(bounds, (item["lon"], item["lat"]))
        ]
        candidates = []
        for place in places:
            location = (place["lon"], place["lat"])
            clearance = min(_metres(location, spot) for spot in spots)
            preference = destination_preference(origin, location, clearance, wind_from, wind_speed)
            if preference is None:
                continue
            node, snap_m = snap(location, used)
            if node is None or snap_m > MAX_SNAP_M:
                continue
            rank = PLACE_RANK[place["tags"]["place"]]
            candidates.append(((preference, rank, -clearance), location, place, node, round(snap_m)))
        candidates.sort(key=lambda item: item[0])
        destinations = []
        for _, location, place, node, snap_m in _spread(candidates, origin, MAX_DESTINATIONS):
            if node.node_id in used:
                continue
            used.add(node.node_id)
            tags = place["tags"]
            destinations.append({
                "destination_id": f"destination_live_{place['id']}",
                "name": tags["name"],  # OSM place type and snap distance stay out of the display name
                "position": {"type": "Point", "coordinates": list(node.position)},
                "source": road_source_id, "provenance": "observed", "verification_status": "unverified",
            })
        if not destinations:
            raise LiveScenarioError(
                422, "no_live_destinations",
                "No named OpenStreetMap town or village reachable by road lies outside the detection area.",
            )

        start_candidates = [
            (abs(_metres(origin, node.position) - 1500), node.position, node) for node in unique
            if node.node_id not in used and START_RANGE_M[0] <= _metres(origin, node.position) <= START_RANGE_M[1]
        ]
        if not start_candidates:
            start_candidates = [(_metres(origin, node.position), node.position, node) for node in unique if node.node_id not in used]
        start_candidates.sort(key=lambda item: item[0])
        starts = []
        for index, (_, location, node) in enumerate(_spread(start_candidates, origin, MAX_STARTS, 90.0), start=1):
            used.add(node.node_id)
            distance = _metres(origin, location) / 1000
            direction = COMPASS[int((_bearing(origin, location) + 22.5) // 45) % 8]
            starts.append({
                "id": f"start_live_{index}", "provenance": "synthetic",
                "name": f"Demonstration start {distance:.1f} km {direction} of the detection (road graph node)",
                "position": {"type": "Point", "coordinates": list(node.position)},
            })

        fire_sources, observations = [], []
        by_source: dict[str, list[tuple[Hotspot, SourceSnapshot]]] = {}
        for item in cluster:
            by_source.setdefault(item[0].source_id, []).append(item)
        for source_id, items in sorted(by_source.items()):
            snapshot = items[0][1]
            received = _seconds(snapshot.retrieved_at)
            fire_sources.append({
                "source_id": source_id, "name": snapshot.name,
                "dataset_reference": f"{FIRMS_REFERENCE} VIIRS 375 m active fire 24 h regional file",
                "provenance": "observed",
                "observed_at": _utc(max(spot.observed_at for spot, _ in items)), "available_at": _utc(received),
                "source_url": FIRMS_REFERENCE,
                "availability_evidence": (
                    f"Retrieved by WHICH WAY from the public FIRMS file at {_utc(received)}"
                    + (f" (file last modified {_utc(snapshot.updated_at)})" if snapshot.updated_at else "")
                    + ", before the forecast reference time."
                ),
                "coverage": list(bounds), "crs": "OGC:CRS84", "attribution": FIRMS_ATTRIBUTION,
                "limitations": [
                    "Each detection is the centre of a ~375 m VIIRS pixel with a thermal anomaly; it is not a mapped fire perimeter.",
                    "ASSUMPTION: FIRMS active fire detections are used as active-fire seeds; some may be non-wildfire heat sources.",
                    "Only nominal and high confidence detections are used. Clouds, smoke and overpass timing can hide fire.",
                    "The fire may have changed between the satellite overpass and the forecast reference time.",
                ],
            })
            for spot, _ in items:
                # The record enters this forecasting workflow when the scenario is built (the reference time);
                # the earlier provider retrieval is the source availability.
                observations.append({
                    "observation_id": "", "source_id": source_id, "observed_at": _utc(spot.observed_at),
                    "received_at": _utc(reference), "observation_type": "active_fire", "provenance": "observed",
                    "geometry": {"type": "Point", "coordinates": [spot.longitude, spot.latitude]},
                })
        # Newest acquisitions first so the default selection seeds the forecast with the latest overpass.
        observations.sort(key=lambda item: (item["observed_at"], item["source_id"], item["geometry"]["coordinates"]), reverse=True)
        for index, item in enumerate(observations, start=1):
            acquired = item["observed_at"].replace("-", "").replace(":", "")[:13]
            item["observation_id"] = f"{item['source_id']}_{acquired}_{index:03d}"

        dropped = [tier_name for tier_name in ("service", "living_street", "residential", "unclassified")
                   if tier_name not in HIGHWAY_TIERS[tier]]
        dropped_on_foot = [name for name in overpass.osm.PEDESTRIAN_HIGHWAYS if name not in PEDESTRIAN_TIERS[walking_tier]]
        road_source = {
            "source_id": road_source_id, "name": "OpenStreetMap via Overpass API (live download)",
            "dataset_reference": (
                f"OSM database state {osm_base} (Overpass timestamp_osm_base), downloaded at {_utc(road_at)}"
                if osm_base else f"OSM database state downloaded at {_utc(road_at)}"
            ),
            "provenance": "observed", "observed_at": _utc(road_at), "available_at": _utc(road_at),
            "downloaded_at": _utc(road_at), "sha256": hashlib.sha256(road_bytes).hexdigest(), "source_url": road_url,
            "availability_evidence": f"Downloaded by WHICH WAY at {_utc(road_at)}, before the forecast reference time.",
            "coverage": list(bounds), "crs": "OGC:CRS84",
            "attribution": "© OpenStreetMap contributors, ODbL 1.0. Retrieved via the Overpass API.",
            "limitations": [
                "Durations use road-class speed assumptions capped by numeric OSM speed limits where available.",
                "ASSUMPTION: walking durations use 1.2 m/s on paved ways, 1.0 m/s on tracks and paths, 0.5 m/s on steps.",
                "Only the largest connected car graph and the walking ways joined to it are kept; roads within "
                f"{overpass.EDGE_MARGIN_DEG} deg of the area edge are dropped.",
                *([f"Road classes dropped to fit the {MAX_EDGES}-edge budget: {', '.join(dropped)}."] if dropped else []),
                *([f"Pedestrian ways dropped to fit the {MAX_PEDESTRIAN_EDGES}-edge walking budget: "
                   f"{', '.join(dropped_on_foot)}."] if dropped_on_foot else []),
                "Live traffic, closures, checkpoints and turn restrictions are not represented.",
                "Destinations are real OSM places that are not verified as safe, open or able to receive people.",
            ],
        }
        wind_source = {
            "source_id": wind_source_id, "name": "Open-Meteo forecast API, current 10 m wind",
            "dataset_reference": (
                f"Open-Meteo current conditions step {current['time']} UTC at grid point {weather.get('latitude')}N "
                f"{weather.get('longitude')}E (requested {round(anchor.latitude, 4)}N {round(anchor.longitude, 4)}E)"
            ),
            # Labelled observed (non-synthetic) because the manifest has no model category, as for ERA5 in EMSR435.
            "provenance": "observed", "observed_at": _utc(min(wind_step, wind_at)), "available_at": _utc(wind_at),
            "downloaded_at": _utc(wind_at), "sha256": hashlib.sha256(wind_bytes).hexdigest(), "source_url": wind_url,
            "availability_evidence": f"Downloaded by WHICH WAY at {_utc(wind_at)}, before the forecast reference time.",
            "coverage": list(bounds), "crs": "OGC:CRS84",
            "attribution": "Weather data by Open-Meteo.com (CC BY 4.0).",
            "limitations": [
                "ASSUMPTION: a numerical weather model value is labelled observed because the manifest has no model category.",
                f"ASSUMPTION: the 15-minute step {current['time']} UTC is applied at the forecast reference time {_utc(reference)}.",
                "A single grid value is applied homogeneously over the whole area and forecast horizon.",
            ],
        }
        nearest_place = min(places, key=lambda item: _metres(origin, (item["lon"], item["lat"])), default=None)
        where = (
            f"near {nearest_place['tags']['name']}" if nearest_place is not None
            else f"at {anchor.latitude:.3f} N {anchor.longitude:.3f} E"
        )
        assumptions = [
            "spread rates are the EMSR435 literature assumption, not calibrated",
            "FIRMS pixel centres seed the fire; no perimeter",
            "one current model wind value for the whole area and horizon",
            "destinations are real places, not verified as safe or open",
            "start positions are demonstration road nodes",
        ]
        if clamped:
            assumptions.append("the area is cropped at a UTM zone or hemisphere edge")
        scenario = {
            "name": f"Current event · live data: FIRMS detection {where}, {anchor.observed_at:%d %b %Y %H:%M} UTC",
            "description": (
                f"Built on demand at {_utc(reference)} from {len(observations)} NASA FIRMS VIIRS detections of the last "
                f"24 h within {CLUSTER_RADIUS_M / 1000:g} km, OpenStreetMap roads ({len(graph.edges)} directed edges) and "
                f"Open-Meteo current wind ({wind_speed:g} m/s from {wind_from:g} deg). Assumptions: "
                + "; ".join(assumptions) + "."
            ),
            "inputs": {
                "scenario_id": f"{LIVE_PREFIX}{stamp}_{hashlib.sha256(f'{origin}{stamp}'.encode()).hexdigest()[:6]}",
                "scenario_type": "current", "bounds": list(bounds), "metric_crs": crs,
                "forecast_reference_time": _utc(reference),
                "sources": [*fire_sources, road_source, wind_source],
                "observations": observations,
                "wind": {"source_id": wind_source_id, "valid_at": _utc(reference), "wind_speed_m_s": wind_speed, "wind_from_deg": wind_from},
                "road_network": graph.model_dump(mode="json"),
                "frame_cell_size_m": _cell_size(bounds),
                "spread_rate_assumption": {**SPREAD_RATES, "basis": SPREAD_BASIS},
            },
            "demonstration_start_positions": starts,
            "evacuation_points": destinations,
        }
        return ScenarioDefinition.model_validate(scenario)


class LiveScenarioRegistry:
    """Register built scenarios in the running catalog and persist them under private storage.

    At most limit live scenarios are kept. When the limit is reached, the oldest ones (by forecast reference time)
    that are not protected and older than PRUNE_MIN_AGE are deleted from disk and the catalog. protected returns the
    scenario ids still in use (an active incident with a forecast valid now, or a forecast still running).
    """

    def __init__(
        self, storage: Path, scenes: dict[str, ScenarioDefinition], *, limit: int | None = None,
        protected: Callable[[], set[str]] = set, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.folder = storage / LIVE_DIRECTORY
        self.scenes = scenes
        self.limit = live_scenario_limit() if limit is None else limit
        self.protected = protected
        self.clock = clock
        self.lock = threading.Lock()

    def _make_room(self, incoming: str | None = None) -> None:
        """Caller holds the lock. Prune until one more scenario fits, or raise live_scenario_limit."""
        live = [key for key in list(self.scenes) if key.startswith(LIVE_PREFIX)]
        if incoming in live or len(live) < self.limit:
            return
        keep = self.protected()
        cutoff = self.clock() - PRUNE_MIN_AGE
        candidates = sorted(
            (key for key in live if key not in keep and self.scenes[key].inputs.forecast_reference_time <= cutoff),
            key=lambda key: (self.scenes[key].inputs.forecast_reference_time, key),
        )
        excess = len(live) - self.limit + 1
        if len(candidates) < excess:
            raise LiveScenarioError(409, "live_scenario_limit", "The live scenario limit is reached on this server.")
        for key in candidates[:excess]:
            (self.folder / f"{key}.json").unlink(missing_ok=True)
            self.scenes.pop(key, None)
        logger.info("Pruned %d old live scenarios", excess)

    def ensure_capacity(self) -> None:
        """Check (and prune for) room for one more scenario before any download starts."""
        with self.lock:
            self._make_room()

    def register(self, scenario: ScenarioDefinition) -> None:
        identifier = scenario.inputs.scenario_id
        with self.lock:
            self._make_room(identifier)
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"{identifier}.json"
            temporary = path.with_suffix(".tmp")
            temporary.write_text(scenario.model_dump_json(exclude_none=True), encoding="utf-8", newline="\n")
            os.replace(temporary, path)
            self.scenes[identifier] = scenario
