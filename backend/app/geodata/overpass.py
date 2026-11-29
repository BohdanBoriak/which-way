"""Convert Overpass API JSON (ways with their nodes) into a directed RoadNetwork with the importer rules of osm.py.

Edges carry travel modes: car roads are driving (in their legal directions) and walking (both directions unless
foot access is denied); pedestrian ways (footway, path, track, steps ...) are walking-only in both directions.

Shared by the bundled EMSR435 build script and live scenarios built on demand from current detections.
"""

from collections import defaultdict
from collections.abc import Iterable

from pyproj import Transformer

from app.geodata import osm
from app.geodata.models import Bounds, RoadEdge, RoadNetwork, RoadNode


# Every class the importer reads: car roads first, then ways only for people on foot.
HIGHWAYS = "|".join(osm.WALKING_HIGHWAYS)
DRIVING_HIGHWAYS = tuple(osm.DEFAULT_SPEED_KPH)
KEPT_TAG_PREFIXES = osm.KEPT_TAG_PREFIXES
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


def _walking_only(edge: RoadEdge) -> RoadEdge:
    """The walking part of an edge whose driving part is outside the kept car graph."""
    assert edge.walking_time_s is not None
    return edge.model_copy(update={
        "modes": frozenset({"walking"}), "speed_m_s": round(osm.walking_speed_m_s(edge.tags.get("highway", "")), 4),
        "travel_time_s": edge.walking_time_s, "speed_basis": "road_class_assumption",
    })


def connected_edges(edges: list[RoadEdge]) -> list[RoadEdge]:
    """Keep the largest connected car graph, and the walking network wherever it can reach that car graph.

    Driving: the largest weakly connected component of the driving edges (as before walking was added).
    Walking: every weakly connected component of the walking edges that shares at least one node with the kept
    car graph. Destinations and demonstration starts are car graph nodes, so such a component can reach a
    destination on foot; a footpath network that never touches the car graph cannot and is dropped. A walking
    component is not required to be the largest one, so forest paths joined to the roads stay even when they are
    not connected to each other. An edge kept only for walking loses its driving mode.
    """
    car = largest_component([edge for edge in edges if "driving" in edge.modes])
    car_ids = {edge.edge_id for edge in car}
    car_nodes = {node for edge in car for node in (edge.from_node_id, edge.to_node_id)}
    parent: dict[str, str] = {}

    def find(node: str) -> str:
        while parent.setdefault(node, node) != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    walking = [edge for edge in edges if "walking" in edge.modes]
    for edge in walking:
        parent[find(edge.from_node_id)] = find(edge.to_node_id)
    reaching = {find(node) for node in car_nodes if node in parent}
    kept = []
    for edge in edges:
        on_foot = "walking" in edge.modes and find(edge.from_node_id) in reaching
        if edge.edge_id in car_ids:
            kept.append(edge)
        elif on_foot:
            kept.append(edge if edge.modes == {"walking"} else _walking_only(edge))
    return kept


def driving_node_ids(edges: Iterable[RoadEdge]) -> set[str]:
    """Nodes touched by a driving edge: places and starts snap to these so a car can reach them."""
    return {node for edge in edges if "driving" in edge.modes for node in (edge.from_node_id, edge.to_node_id)}


def road_edges(
    elements: Iterable[dict], bounds: Bounds, metric_crs: str, highways: Iterable[str] | None = None,
) -> tuple[list[RoadEdge], dict[int, dict]]:
    """Directed edges with travel modes (see connected_edges for what is kept), and the OSM nodes by id."""
    elements = list(elements)
    allowed = set(highways) if highways is not None else set(osm.WALKING_HIGHWAYS)
    transformer = Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True)
    nodes = {item["id"]: item for item in elements if item["type"] == "node"}
    ways = [
        item for item in elements
        if item["type"] == "way" and item.get("tags", {}).get("highway") in allowed
        and item.get("tags", {}).get("highway") in osm.WALKING_HIGHWAYS
    ]
    west, south, east, north = bounds
    margin = EDGE_MARGIN_DEG
    inner = (west + margin, south + margin, east - margin, north - margin)
    inside = {node_id for node_id, node in nodes.items() if osm.contains(inner, (node["lon"], node["lat"]))}
    by_car = {node_id for node_id in inside if osm._node_passable(nodes[node_id].get("tags", {}))}
    on_foot = {node_id for node_id in inside if osm._node_passable_on_foot(nodes[node_id].get("tags", {}))}
    usage: dict[int, int] = defaultdict(int)
    for way in ways:
        for index, node_id in enumerate(way["nodes"]):
            usage[node_id] += 2 if index in (0, len(way["nodes"]) - 1) else 1
    edges: list[RoadEdge] = []
    for way in ways:
        tags = {key: value for key, value in way["tags"].items() if key.split(":")[0] in KEPT_TAG_PREFIXES}
        direction_modes = osm.way_modes(tags)
        way_modes = frozenset().union(*direction_modes.values())
        if not way_modes:
            continue
        # Split into pieces of segments with the same modes (a segment carries a mode when both of its nodes are
        # passable for it), then at junctions (nodes shared by several ways, including pedestrian ways, or way ends).
        pieces: list[tuple[list[int], frozenset[str]]] = []
        piece: list[int] = []
        piece_modes: frozenset[str] = frozenset()
        for first, second in zip(way["nodes"], way["nodes"][1:]):
            segment = frozenset(
                mode for mode in way_modes
                if (by_car if mode == "driving" else on_foot).issuperset((first, second))
            )
            if piece and (segment != piece_modes or usage[first] > 1):
                pieces.append((piece, piece_modes))
                piece = []
            if not segment:
                continue
            if not piece:
                piece = [first]
            piece.append(second)
            piece_modes = segment
        if piece:
            pieces.append((piece, piece_modes))
        # A piece that returns to its first node (a loop between two visits of one junction) is cut in two.
        pieces = [
            part for piece, piece_modes in pieces
            for part in (
                [(piece[: len(piece) // 2 + 1], piece_modes), (piece[len(piece) // 2:], piece_modes)]
                if piece[0] == piece[-1] and len(piece) > 2 else [(piece, piece_modes)]
            )
        ]
        for direction, modes_of_direction in direction_modes.items():
            for number, (piece, piece_modes) in enumerate(pieces):
                modes = piece_modes & modes_of_direction
                if not modes:
                    continue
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
                speeds = osm.edge_speeds(tags, direction, modes, length)
                walking = speeds["walking_time_s"]
                edges.append(RoadEdge(
                    edge_id=f"osm_{way['id']}_{number}_{direction}",
                    from_node_id=f"osm_{ordered[0]}", to_node_id=f"osm_{ordered[-1]}",
                    coordinates=tuple(coordinates), length_m=round(length, 2), speed_m_s=round(speeds["speed_m_s"], 4),
                    travel_time_s=round(speeds["travel_time_s"], 3), speed_basis=speeds["speed_basis"],
                    osm_way_id=way["id"], tags=tags, modes=modes,
                    walking_time_s=round(walking, 3) if walking is not None else None,
                ))
    return connected_edges(edges), nodes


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
