"""Build the bundled historical EMSR435 scenario (Chornobyl exclusion zone wildfire, April 2020).

Reproducible: every download is cached with its SHA-256 next to it and re-used on later runs.

    python -m scripts.build_emsr435 --cache <scratch dir>

Inputs
- Copernicus EMS EMSR435 AOI01 Delineation Monit03 vector package (pinned SHA-256).
- OpenStreetMap road state at the forecast reference time via an Overpass API attic query.
- ERA5 10 m wind at the forecast reference time via the Open-Meteo historical archive.

The output is a package resource, ``app/geodata/emsr435/scenario.json``.
"""

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zipfile import ZipFile

from pyproj import Transformer
from shapely import make_valid
from shapely.geometry import MultiPolygon as ShapelyMultiPolygon, Polygon as ShapelyPolygon, box, mapping, shape

from app.geodata import copernicus, osm
from app.geodata.cache import Download, fetch, write_json
from app.geodata.models import RoadEdge, RoadNetwork, RoadNode
from app.scenarios import ScenarioDefinition


SCENARIO_ID = "scenario_emsr435"
REFERENCE_TIME = "2020-04-23T19:00:00Z"
# ASSUMPTION: the activation page shows delivery "2020-04-23 18:53:07" without an offset. Reading it as UTC
# is the latest plausible interpretation (European local time would make the true UTC instant earlier);
# rounding up to the next full hour gives a conservative availability that also matches an hourly ERA5 step.
ASSUMED_AVAILABLE_AT = REFERENCE_TIME
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OPEN_METEO_URL = "https://archive-api.open-meteo.com/v1/archive"
HIGHWAYS = "|".join(osm.DEFAULT_SPEED_KPH)
# The forecast domain must lie inside one UTM zone. AOI01 starts at 29.970 E, west of the UTM 36N limit (30 E),
# so the scenario is cropped at 30.0 E; burned polygons are clipped to that edge (recorded as a limitation).
UTM36_WEST = 30.0
# Fire-area sample point for the wind (centroid of the Monit03 active-flame points).
WIND_POINT = (30.24, 51.415)
ROAD_SOURCE_ID = "osm_overpass_20200423"
WIND_SOURCE_ID = "era5_open_meteo_20200423"
KEPT_TAG_PREFIXES = {*osm.ACCESS_KEYS, "highway", "junction", "oneway", "maxspeed", "area"}
# Real places (OSM nodes in the same attic snapshot). Coordinates are snapped to the nearest graph node.
# Names are plain place names for the interfaces; the OSM source stays in "source"/"provenance" and in the trailing
# comments (OSM tag of each place).
# Chornobyl town itself lies south of the Leliv checkpoint barrier, which the importer treats as impassable,
# so the checkpoint (the exit of the inner zone toward the town) is the destination.
DESTINATIONS = (
    ("destination_emsr435_leliv", "Leliv checkpoint", 2828280203),  # OSM barrier=border_control, toward Chornobyl town
    ("destination_emsr435_prypiat", "Prypiat", 127835001),  # OSM place=town
    ("destination_emsr435_chornobyl2", "Chornobyl-2", 5006767602),  # OSM locality
)
STARTS = (
    ("start_emsr435_kopachi", "Kopachi", (30.1280067, 51.3523915)),  # demonstration start near Kopachi (OSM locality)
    ("start_emsr435_yaniv", "Yaniv station", (30.0553543, 51.3921142)),  # demonstration start near Yaniv station (OSM village)
    ("start_emsr435_novoshepelychi", "Novoshepelychi", (30.02186, 51.419102)),  # demonstration start near Novoshepelychi (OSM village)
)
# ASSUMPTION: scenario-level directional spread rates (m/s) for a ~2.6 m/s 10 m wind over cured grass and
# pine litter. Order of magnitude from the CSIRO grassland model (Cheney et al. 1998, head rate about
# 1.2 m/s for fully cured grass at 9 km/h, reduced by half for spring moisture and partial curing) and
# from published surface-fire rates in Polesie pine litter (0.01-0.1 m/s). Not calibrated for this fire.
# The ~20 x 22 km domain exceeds the frame grid budget at the default 60 m cells.
FRAME_CELL_SIZE_M = 100.0
SPREAD_RATES = {"head_m_s": 0.4, "back_m_s": 0.02, "transverse_m_s": 0.08}


def _download_post(url: str, payload: dict[str, str], path: Path) -> Download:
    """POST once and cache the raw response with its digest; later runs reuse the cached bytes."""
    record_path = path.with_name(path.name + ".download.json")
    if path.is_file() and record_path.is_file():
        record = Download(**json.loads(record_path.read_bytes()))
        if hashlib.sha256(path.read_bytes()).hexdigest() == record.sha256:
            return record
    body = urlencode(payload).encode()
    request = Request(url, data=body, headers={"User-Agent": "WHICH-WAY/0.1 geodata preparation"})
    with urlopen(request, timeout=300) as response:
        data = response.read()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    record = Download(url, len(data), hashlib.sha256(data).hexdigest(), datetime.now(UTC).isoformat())
    write_json(record_path, asdict(record))
    return record


def _download_get(url: str, path: Path) -> Download:
    record_path = path.with_name(path.name + ".download.json")
    if path.is_file() and record_path.is_file():
        record = Download(**json.loads(record_path.read_bytes()))
        if hashlib.sha256(path.read_bytes()).hexdigest() == record.sha256 and record.url == url:
            return record
    with urlopen(Request(url, headers={"User-Agent": "WHICH-WAY/0.1 geodata preparation"}), timeout=60) as response:
        data = response.read()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    record = Download(url, len(data), hashlib.sha256(data).hexdigest(), datetime.now(UTC).isoformat())
    write_json(record_path, asdict(record))
    return record


def _round(position: tuple[float, float]) -> tuple[float, float]:
    return (round(position[0], 7), round(position[1], 7))


def _polygonal(geometry):
    parts = [part for part in getattr(geometry, "geoms", [geometry]) if isinstance(part, (ShapelyPolygon, ShapelyMultiPolygon))]
    polygons = [poly for part in parts for poly in getattr(part, "geoms", [part])]
    if not polygons:
        return None
    return ShapelyMultiPolygon(polygons) if len(polygons) > 1 else polygons[0]


def observations(archive: Path, download: Download) -> tuple[dict, list[dict], list[str], list[str], tuple]:
    source, parsed = copernicus.read_fire_data(archive, download)
    west, south, east, north = source.coverage
    bounds = (max(west, UTM36_WEST), south, east, north)
    window = box(*bounds)
    repaired, clipped = [], []
    result = []
    for item in parsed:
        data = item.model_dump(mode="json")
        data["received_at"] = ASSUMED_AVAILABLE_AT
        if item.observation_type == "burned_area":
            geometry = shape(data["geometry"])
            if not geometry.is_valid:
                fixed = _polygonal(make_valid(geometry))
                if fixed is None or not fixed.is_valid or abs(fixed.area - geometry.buffer(0).area) > 0.01 * geometry.buffer(0).area:
                    raise ValueError(f"Unexpected repair outcome for {item.observation_id}")
                geometry = fixed
                repaired.append(item.observation_id)
            if not window.contains(geometry):
                geometry = _polygonal(geometry.intersection(window))
                clipped.append(item.observation_id)
                if geometry is None or geometry.is_empty:
                    continue
            data["geometry"] = json.loads(json.dumps(mapping(geometry)))
        elif not window.contains(shape(data["geometry"])):
            raise ValueError(f"{item.observation_id} lies outside the UTM 36N scenario window")
        result.append(data)
    source_data = source.model_dump(mode="json")
    source_data["available_at"] = ASSUMED_AVAILABLE_AT
    source_data["availability_evidence"] = (
        f"{copernicus.ACTIVATION_URL} displays delivery {copernicus.DISPLAYED_DELIVERY} without a time zone. "
        f"ASSUMPTION: availability set to {ASSUMED_AVAILABLE_AT}, the displayed value read as UTC (latest plausible "
        "reading) rounded up to the next full hour."
    )
    source_data["limitations"] = [
        *source_data["limitations"],
        f"ASSUMPTION: received/available time {ASSUMED_AVAILABLE_AT} is derived from the displayed delivery time, not from a verified UTC timestamp.",
        *(f"{name}: self-intersecting ring repaired with GEOS make_valid; area preserved within 1%." for name in repaired),
        *(f"{name}: clipped at {UTM36_WEST} E (UTM 36N limit); the AOI strip west of it is outside the scenario." for name in clipped),
    ]
    return source_data, result, repaired, clipped, bounds


def roads(path: Path, download: Download, bounds: tuple[float, float, float, float]) -> tuple[dict, RoadNetwork]:
    data = json.loads(path.read_bytes())
    transformer = Transformer.from_crs("EPSG:4326", copernicus.METRIC_CRS, always_xy=True)
    nodes = {item["id"]: item for item in data["elements"] if item["type"] == "node"}
    ways = [item for item in data["elements"] if item["type"] == "way" and item.get("tags", {}).get("highway") in osm.DEFAULT_SPEED_KPH]
    west, south, east, north = bounds
    # Keep the exposure tube of each road comfortably inside the scenario so Road Clock can evaluate it.
    margin = 0.004
    inner = (west + margin, south + margin, east - margin, north - margin)
    passable = {
        node_id for node_id, node in nodes.items()
        if osm._node_passable(node.get("tags", {})) and osm.contains(inner, (node["lon"], node["lat"]))
    }
    usage: dict[int, int] = defaultdict(int)
    for way in ways:
        for index, node_id in enumerate(way["nodes"]):
            usage[node_id] += 2 if index in (0, len(way["nodes"]) - 1) else 1
    edges: list[RoadEdge] = []
    for way in ways:
        tags = {key: value for key, value in way["tags"].items() if key.split(":")[0] in KEPT_TAG_PREFIXES}
        highway = tags["highway"]
        if tags.get("area") == "yes":
            continue
        # Split into runs of passable nodes, then at junctions (nodes shared by several ways or way ends).
        runs, run = [], []
        for node_id in way["nodes"]:
            if node_id in passable:
                run.append(node_id)
            else:
                if len(run) > 1:
                    runs.append(run)
                run = []
        if len(run) > 1:
            runs.append(run)
        pieces = []
        for run in runs:
            piece = [run[0]]
            for node_id in run[1:]:
                piece.append(node_id)
                if usage[node_id] > 1 and node_id != run[-1]:
                    pieces.append(piece)
                    piece = [node_id]
            if len(piece) > 1:
                pieces.append(piece)
        for direction in osm._directions(tags):
            if not osm._allowed(tags, direction):
                continue
            class_speed = osm.DEFAULT_SPEED_KPH[highway]
            maxspeed = osm._maxspeed_kph(tags.get(f"maxspeed:{direction}", tags.get("maxspeed", "")))
            speed_kph = min(class_speed, maxspeed) if maxspeed is not None else class_speed
            basis = "osm_maxspeed" if maxspeed is not None and maxspeed <= class_speed else "road_class_assumption"
            for number, piece in enumerate(pieces):
                ordered = piece if direction == "forward" else piece[::-1]
                coordinates = []
                for node_id in ordered:
                    position = _round((nodes[node_id]["lon"], nodes[node_id]["lat"]))
                    if not coordinates or coordinates[-1] != position:
                        coordinates.append(position)
                if len(coordinates) < 2 or coordinates[0] == coordinates[-1]:
                    continue
                projected = [transformer.transform(*position) for position in coordinates]
                length = sum(((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5 for (x1, y1), (x2, y2) in zip(projected, projected[1:]))
                speed = speed_kph / 3.6
                edges.append(RoadEdge(
                    edge_id=f"osm_{way['id']}_{number}_{direction}",
                    from_node_id=f"osm_{ordered[0]}", to_node_id=f"osm_{ordered[-1]}",
                    coordinates=tuple(coordinates), length_m=round(length, 2), speed_m_s=round(speed, 4),
                    travel_time_s=round(length / speed, 3), speed_basis=basis, osm_way_id=way["id"], tags=tags,
                ))
    edges = _largest_component(edges)
    node_ids = sorted({node for edge in edges for node in (edge.from_node_id, edge.to_node_id)})
    graph = RoadNetwork(
        source_id=ROAD_SOURCE_ID,
        nodes=tuple(RoadNode(node_id=node_id, position=_round((nodes[int(node_id[4:])]["lon"], nodes[int(node_id[4:])]["lat"]))) for node_id in node_ids),
        edges=tuple(edges),
    )
    source = {
        "source_id": ROAD_SOURCE_ID,
        "name": "OpenStreetMap via Overpass API (attic query)",
        "dataset_reference": f"OSM database state at {REFERENCE_TIME} (Overpass [date:\"{REFERENCE_TIME}\"])",
        "provenance": "observed",
        "observed_at": REFERENCE_TIME,
        "available_at": REFERENCE_TIME,
        "downloaded_at": download.downloaded_at,
        "sha256": download.sha256,
        "source_url": OVERPASS_URL,
        "availability_evidence": (
            f"Overpass attic query returns the OSM map state as of {REFERENCE_TIME}; OSM edits are public within minutes, "
            "so this state was available at the cutoff."
        ),
        "coverage": list(bounds),
        "crs": "OGC:CRS84",
        "attribution": "© OpenStreetMap contributors, ODbL 1.0. Retrieved via the Overpass API.",
        "limitations": [
            "Mapped roads in the exclusion zone; access control at checkpoints and closures in April 2020 are not represented.",
            "Durations use road-class speed assumptions capped by numeric OSM speed limits where available.",
            "Only the largest connected component is kept; roads within 0.004 deg of the scenario edge are dropped.",
            "Turn relations and temporary incident closures are outside this base graph.",
        ],
    }
    return source, graph


def _largest_component(edges: list[RoadEdge]) -> list[RoadEdge]:
    parent: dict[str, str] = {}

    def find(node: str) -> str:
        while parent.setdefault(node, node) != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for edge in edges:
        parent[find(edge.from_node_id)] = find(edge.to_node_id)
    sizes: dict[str, int] = defaultdict(int)
    for edge in edges:
        sizes[find(edge.from_node_id)] += 1
    root = max(sizes, key=sizes.get)
    return [edge for edge in edges if find(edge.from_node_id) == root]


def wind(path: Path, download: Download, bounds: tuple[float, float, float, float]) -> tuple[dict, dict]:
    data = json.loads(path.read_bytes())
    stamp = REFERENCE_TIME.removesuffix(":00Z")
    index = data["hourly"]["time"].index(stamp)
    speed = data["hourly"]["wind_speed_10m"][index]
    direction = data["hourly"]["wind_direction_10m"][index] % 360
    source = {
        "source_id": WIND_SOURCE_ID,
        "name": "ERA5 reanalysis (Copernicus Climate Change Service) via the Open-Meteo historical archive",
        "dataset_reference": (
            f"ERA5 hourly 10 m wind at {REFERENCE_TIME}, grid cell {data['latitude']}N {data['longitude']}E "
            f"(requested {WIND_POINT[1]}N {WIND_POINT[0]}E)"
        ),
        # ERA5 assimilates observations into a model. The public manifest only distinguishes observed and
        # synthetic inputs, so it is recorded as observed (real, non-synthetic) with this stated in limitations.
        "provenance": "observed",
        "observed_at": REFERENCE_TIME,
        "available_at": REFERENCE_TIME,
        "downloaded_at": download.downloaded_at,
        "sha256": download.sha256,
        "source_url": download.url,
        "availability_evidence": (
            "ASSUMPTION: ERA5 is a reanalysis published days later; it stands in for the operational analysis or "
            "short-range forecast that would have been available at the cutoff."
        ),
        "coverage": list(bounds),
        "crs": "OGC:CRS84",
        "attribution": "Contains modified Copernicus Climate Change Service information (ERA5), CC BY 4.0, via Open-Meteo.com.",
        "limitations": [
            "A single 0.25 degree ERA5 grid value is applied homogeneously over the whole scenario and horizon.",
            "ASSUMPTION: reanalysis used in place of the real-time wind available at the cutoff.",
            "ERA5 is a model reanalysis that assimilates observations; it is labelled observed (non-synthetic) because the manifest has no reanalysis category.",
        ],
    }
    return source, {"source_id": WIND_SOURCE_ID, "valid_at": REFERENCE_TIME, "wind_speed_m_s": speed, "wind_from_deg": direction}


def _nearest(graph: RoadNetwork, position: tuple[float, float], used: set[str]) -> RoadNode:
    lon, lat = position
    cos = 0.62  # cos(51.4 deg)
    return min(
        (node for node in graph.nodes if node.node_id not in used),
        key=lambda node: ((node.position[0] - lon) * cos) ** 2 + (node.position[1] - lat) ** 2,
    )


def build(cache: Path, output: Path) -> dict:
    archive = cache / "monit03.zip"
    vector = fetch(copernicus.VECTOR_URL, archive, size=copernicus.VECTOR_SIZE, sha256=copernicus.VECTOR_SHA256)
    fire_source, fire_observations, repaired, clipped, bounds = observations(archive, vector)
    west, south, east, north = bounds
    road_query = (
        f'[out:json][timeout:180][date:"{REFERENCE_TIME}"][bbox:{south},{west},{north},{east}];'
        f'way[highway~"^({HIGHWAYS})$"];(._;>;);out body;'
    )
    road_path = cache / "overpass_roads_20200423T1900Z_utm36.json"
    road_download = _download_post(OVERPASS_URL, {"data": road_query}, road_path)
    place_query = f'[out:json][timeout:60][date:"{REFERENCE_TIME}"][bbox:{south},{west},{north},{east}];node[place];out body;'
    place_path = cache / "overpass_places_20200423T1900Z_utm36.json"
    _download_post(OVERPASS_URL, {"data": place_query}, place_path)
    wind_url = OPEN_METEO_URL + "?" + urlencode({
        "latitude": WIND_POINT[1], "longitude": WIND_POINT[0], "start_date": "2020-04-23", "end_date": "2020-04-23",
        "hourly": "wind_speed_10m,wind_direction_10m", "wind_speed_unit": "ms", "timezone": "GMT", "models": "era5",
    })
    wind_path = cache / "open_meteo_era5_20200423.json"
    wind_download = _download_get(wind_url, wind_path)

    road_source, graph = roads(road_path, road_download, bounds)
    wind_source, wind_value = wind(wind_path, wind_download, bounds)
    places = {item["id"]: item for item in json.loads(place_path.read_bytes())["elements"]}
    places.update({item["id"]: item for item in json.loads(road_path.read_bytes())["elements"] if item["type"] == "node"})
    used: set[str] = set()
    snaps: dict[str, float] = {}
    metric = Transformer.from_crs("EPSG:4326", copernicus.METRIC_CRS, always_xy=True)

    def snap_m(a, b) -> float:
        (x1, y1), (x2, y2) = metric.transform(*a), metric.transform(*b)
        return round(((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5)

    destinations = []
    for identifier, name, osm_id in DESTINATIONS:
        place = places[osm_id]
        node = _nearest(graph, (place["lon"], place["lat"]), used)
        used.add(node.node_id)
        snaps[identifier] = snap_m((place["lon"], place["lat"]), node.position)
        destinations.append({
            "destination_id": identifier, "name": name,
            "position": {"type": "Point", "coordinates": list(node.position)},
            "source": ROAD_SOURCE_ID, "provenance": "observed", "verification_status": "unverified",
        })
    starts = []
    for identifier, name, position in STARTS:
        node = _nearest(graph, position, used)
        used.add(node.node_id)
        snaps[identifier] = snap_m(position, node.position)
        starts.append({
            "id": identifier, "name": name, "provenance": "synthetic",
            "position": {"type": "Point", "coordinates": list(node.position)},
        })
    scenario = {
        "name": "Chornobyl exclusion zone wildfire, 23 April 2020 (Copernicus EMSR435)",
        "description": (
            "Historical replay: Copernicus EMS EMSR435 Monit03 active flames and burned areas (SPOT7, 09:04 UTC), "
            "OpenStreetMap roads at the cutoff and ERA5 wind. Availability times, spread rates and wind timeliness are "
            "documented assumptions; destinations are real places that are not officially verified."
        ),
        "inputs": {
            "scenario_id": SCENARIO_ID,
            "scenario_type": "historical",
            "bounds": list(bounds),
            "metric_crs": copernicus.METRIC_CRS,
            "forecast_reference_time": REFERENCE_TIME,
            "sources": [fire_source, road_source, wind_source],
            "observations": fire_observations,
            "wind": wind_value,
            "road_network": graph.model_dump(mode="json"),
            "frame_cell_size_m": FRAME_CELL_SIZE_M,
            "spread_rate_assumption": {
                **SPREAD_RATES,
                "basis": (
                    "ASSUMPTION: literature order-of-magnitude rates for cured grass and pine litter at about 2.6 m/s "
                    "wind (CSIRO grassland model, Cheney et al. 1998; Polesie surface-fire rates). Not calibrated."
                ),
            },
        },
        "demonstration_start_positions": starts,
        "evacuation_points": destinations,
    }
    definition = ScenarioDefinition.model_validate(scenario)
    output.parent.mkdir(parents=True, exist_ok=True)
    text = definition.model_dump_json(exclude_none=True)
    output.write_text(text + "\n", encoding="utf-8", newline="\n")
    return {
        "output": str(output), "bytes": len(text) + 1, "edges": len(graph.edges), "nodes": len(graph.nodes),
        "repaired": repaired, "clipped": clipped, "wind": wind_value, "snap_distance_m": snaps,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, required=True, help="Directory for raw downloads (not in the repo).")
    parser.add_argument(
        "--output", type=Path,
        default=Path(__file__).resolve().parents[1] / "app" / "geodata" / "emsr435" / "scenario.json",
    )
    args = parser.parse_args()
    print(json.dumps(build(args.cache, args.output), indent=2))


if __name__ == "__main__":
    main()
