"""Convert Overpass API JSON (ways with their nodes) into a directed RoadNetwork with the importer rules of osm.py.

Shared by the bundled EMSR435 build script and live scenarios built on demand from current detections.
"""

from collections import defaultdict
from collections.abc import Iterable

from pyproj import Transformer

from app.geodata import osm
from app.geodata.models import Bounds, RoadEdge, RoadNetwork, RoadNode


HIGHWAYS = "|".join(osm.DEFAULT_SPEED_KPH)
KEPT_TAG_PREFIXES = {*osm.ACCESS_KEYS, "highway", "junction", "oneway", "maxspeed", "area"}
# Keep the exposure tube of each road comfortably inside the scenario so Road Clock can evaluate it.
EDGE_MARGIN_DEG = 0.004


def round_position(position: tuple[float, float]) -> tuple[float, float]:
    return (round(position[0], 7), round(position[1], 7))


def largest_component(edges: list[RoadEdge]) -> list[RoadEdge]:
    if not edges:
        return []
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


def road_edges(
    elements: Iterable[dict], bounds: Bounds, metric_crs: str, highways: Iterable[str] | None = None,
) -> tuple[list[RoadEdge], dict[int, dict]]:
    """Directed drivable edges of the largest connected component, and the OSM nodes by id."""
    elements = list(elements)
    allowed = set(highways) if highways is not None else set(osm.DEFAULT_SPEED_KPH)
    transformer = Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True)
    nodes = {item["id"]: item for item in elements if item["type"] == "node"}
    ways = [
        item for item in elements
        if item["type"] == "way" and item.get("tags", {}).get("highway") in allowed
        and item.get("tags", {}).get("highway") in osm.DEFAULT_SPEED_KPH
    ]
    west, south, east, north = bounds
    margin = EDGE_MARGIN_DEG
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
                    position = round_position((nodes[node_id]["lon"], nodes[node_id]["lat"]))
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
    return largest_component(edges), nodes


def road_network(edges: list[RoadEdge], nodes: dict[int, dict], source_id: str) -> RoadNetwork:
    node_ids = sorted({node for edge in edges for node in (edge.from_node_id, edge.to_node_id)})
    return RoadNetwork(
        source_id=source_id,
        nodes=tuple(
            RoadNode(node_id=node_id, position=round_position((nodes[int(node_id[4:])]["lon"], nodes[int(node_id[4:])]["lat"])))
            for node_id in node_ids
        ),
        edges=tuple(edges),
    )
