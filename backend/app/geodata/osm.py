import re
from collections.abc import Callable
from datetime import datetime
from math import dist
from pathlib import Path

from app.geodata.cache import Download
from app.geodata.models import Bounds, Position, RoadEdge, RoadNetwork, RoadNode, SourceMetadata, contains


ARCHIVE_URL = "https://download.geofabrik.de/europe/ukraine/ukraine-200101.osm.pbf"
ARCHIVE_SIZE = 523_932_302
ARCHIVE_SHA256 = "11b2e8592819033eb2f558c0b360c0c1ca0e848e4e49ec4c59c04b1c2c427fc7"
ARCHIVE_LAST_MODIFIED = datetime.fromisoformat("2020-02-19T15:34:23Z")
END_OF_SNAPSHOT_DATE = datetime.fromisoformat("2020-01-02T00:00:00Z")
SOURCE_ID = "osm_ukraine_200101"
DEFAULT_SPEED_KPH = {
    "motorway": 90, "motorway_link": 45, "trunk": 75, "trunk_link": 40,
    "primary": 65, "primary_link": 35, "secondary": 55, "secondary_link": 30,
    "tertiary": 45, "tertiary_link": 25, "unclassified": 35, "residential": 30,
    "service": 20, "living_street": 10,
}
ACCESS_KEYS = ("motorcar", "motor_vehicle", "vehicle", "access")
ALLOWED_ACCESS = {"yes", "permissive", "designated"}
WALKING_SPEED_M_S = 1.2


def _allowed(tags: dict[str, str], direction: str) -> bool:
    if any(
        key in tags
        for access in ACCESS_KEYS
        for key in (f"{access}:conditional", f"{access}:{direction}:conditional")
    ):
        return False
    for key in ACCESS_KEYS:
        value = tags.get(f"{key}:{direction}", tags.get(key))
        if value is not None:
            return value in ALLOWED_ACCESS
    return True


def _directions(tags: dict[str, str]) -> tuple[str, ...]:
    if any(f"{key}:conditional" in tags for key in ("oneway", "oneway:motor_vehicle", "oneway:motorcar")):
        return ()
    oneway = tags.get("oneway:motorcar", tags.get("oneway:motor_vehicle", tags.get("oneway")))
    if oneway == "-1":
        return ("backward",)
    if oneway in {"yes", "true", "1"}:
        return ("forward",)
    if oneway is None and (
        tags.get("junction") in {"roundabout", "circular"} or tags.get("highway") == "motorway"
    ):
        return ("forward",)
    if oneway is None or oneway in {"no", "false", "0"}:
        return ("forward", "backward")
    return ()


def allows_driving(edge: RoadEdge) -> bool:
    """Check access on a prepared directed edge using the importer rules."""
    if "driving" not in edge.modes:
        return False
    # Imported OSM IDs retain the way direction. Other snapshots supply tags in edge direction.
    direction = edge.edge_id.rsplit("_", 1)[-1] if edge.osm_way_id is not None else "forward"
    return edge.tags.get("area") != "yes" and direction in _directions(edge.tags) and _allowed(edge.tags, direction)


def allows_walking(edge: RoadEdge) -> bool:
    """A prepared directed edge is walkable only when marked so and given a walking time."""
    return "walking" in edge.modes and edge.walking_time_s is not None


def _maxspeed_kph(value: str) -> float | None:
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(km/h|kph|mph)?", value.strip())
    if match is None:
        return None
    speed = float(match[1]) * (1.609344 if match[2] == "mph" else 1)
    return speed if speed > 0 else None


def _node_passable(tags: dict[str, str]) -> bool:
    if not (_allowed(tags, "forward") and _allowed(tags, "backward")):
        return False
    if tags.get("barrier") in (None, "no", "cattle_grid"):
        return True
    return any(key in tags for key in ACCESS_KEYS)


def edges_for_way(
    way_id: int,
    node_ids: list[int],
    locations: dict[int, Position],
    tags: dict[str, str],
    project: Callable[[float, float], tuple[float, float]],
) -> list[RoadEdge]:
    highway = tags.get("highway", "")
    if highway not in DEFAULT_SPEED_KPH or tags.get("area") == "yes":
        return []
    roads = []
    for direction in _directions(tags):
        if not _allowed(tags, direction):
            continue
        class_speed = DEFAULT_SPEED_KPH[highway]
        maxspeed = _maxspeed_kph(tags.get(f"maxspeed:{direction}", tags.get("maxspeed", "")))
        speed_m_s = min(class_speed, maxspeed) / 3.6 if maxspeed is not None else class_speed / 3.6
        basis = "osm_maxspeed" if maxspeed is not None and maxspeed <= class_speed else "road_class_assumption"
        for segment, (first, second) in enumerate(zip(node_ids, node_ids[1:])):
            start, end = (first, second) if direction == "forward" else (second, first)
            if start not in locations or end not in locations or locations[start] == locations[end]:
                continue
            coordinates = (locations[start], locations[end])
            length = dist(project(*coordinates[0]), project(*coordinates[1]))
            roads.append(
                RoadEdge(
                    edge_id=f"osm_{way_id}_{segment}_{direction}",
                    from_node_id=f"osm_{start}",
                    to_node_id=f"osm_{end}",
                    coordinates=coordinates,
                    length_m=length,
                    speed_m_s=speed_m_s,
                    travel_time_s=length / speed_m_s,
                    speed_basis=basis,
                    osm_way_id=way_id,
                    tags=tags,
                )
            )
    return roads


def read_historical_roads(
    path: Path, download: Download, bounds: Bounds, metric_crs: str
) -> tuple[SourceMetadata, RoadNetwork]:
    import osmium
    from pyproj import Transformer

    transformer = Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True)
    processor = osmium.FileProcessor(path, osmium.osm.NODE | osmium.osm.WAY)
    locations: dict[int, Position] = {}
    node_edits: dict[int, datetime] = {}
    latest_way_edit: datetime | None = None
    edges: list[RoadEdge] = []
    for entity in processor:
        if entity.is_node():
            point = (entity.location.lon, entity.location.lat)
            if contains(bounds, point):
                tags = {tag.k: tag.v for tag in entity.tags}
                if _node_passable(tags):
                    locations[entity.id] = point
                    node_edits[entity.id] = entity.timestamp
        elif entity.tags.get("highway") in DEFAULT_SPEED_KPH:
            tags = {
                tag.k: tag.v
                for tag in entity.tags
                if tag.k.split(":")[0] in {*ACCESS_KEYS, "highway", "junction", "oneway", "maxspeed", "area"}
            }
            segments = edges_for_way(
                entity.id, [node.ref for node in entity.nodes], locations, tags, transformer.transform
            )
            if segments:
                edges.extend(segments)
                latest_way_edit = max(entity.timestamp, latest_way_edit or entity.timestamp)

    node_ids = sorted({node_id for edge in edges for node_id in (edge.from_node_id, edge.to_node_id)})
    nodes = tuple(RoadNode(node_id=node_id, position=locations[int(node_id[4:])]) for node_id in node_ids)
    network = RoadNetwork(source_id=SOURCE_ID, nodes=nodes, edges=tuple(edges))
    assert latest_way_edit is not None
    latest_edit = max(latest_way_edit, *(node_edits[int(node_id[4:])] for node_id in node_ids))
    if not (datetime.fromisoformat("2004-01-01T00:00:00Z") <= latest_edit < END_OF_SNAPSHOT_DATE):
        raise ValueError("Historical road edit timestamps do not match the pinned snapshot date")
    source = SourceMetadata(
        source_id=SOURCE_ID,
        name="OpenStreetMap via Geofabrik",
        dataset_reference="ukraine-200101.osm.pbf",
        provenance="observed",
        source_url=download.url,
        observed_at=latest_edit,
        available_at=ARCHIVE_LAST_MODIFIED,
        downloaded_at=download.downloaded_at,
        sha256=download.sha256,
        availability_evidence=(
            "Recorded OSM edit timestamps and Geofabrik archive HTTP Last-Modified "
            "on the pinned January 2020 extract URL."
        ),
        coverage=bounds,
        crs="OGC:CRS84",
        attribution="© OpenStreetMap contributors, ODbL 1.0. Extract by Geofabrik.",
        limitations=(
            "The archived map state predates the fire by several months.",
            "The observation timestamp is the latest edit in the extracted graph.",
            "Only road segments whose original nodes both lie within the bounding box are kept.",
            "Access is based on mapped tags. Scoped conditional access and unverified barrier crossings are excluded.",
            "Durations use class assumptions capped by numeric OSM speed limits where available.",
            "Turn relations and temporary incident closures are outside this base graph.",
        ),
    )
    return source, network
