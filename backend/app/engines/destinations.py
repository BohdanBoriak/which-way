"""The exact-node attachment and eligibility policy for driving analyses."""

from collections.abc import Iterable

from app.geodata.models import Position, RoadNetwork, ScenarioType
from app.scenarios import Destination


def unique_nodes(graph: RoadNetwork) -> dict[Position, str | None]:
    by_position: dict[Position, str | None] = {}
    for node in graph.nodes:
        by_position[node.position] = None if node.position in by_position else node.node_id
    return by_position


def eligible_destination(destination: Destination, scenario_type: ScenarioType) -> bool:
    # Historical replays and live current scenarios may route to real but unverified places; route results then
    # carry an explicit warning.
    return destination.verification_status == "officially_verified" or (
        scenario_type == "synthetic" and destination.verification_status == "demonstration"
    ) or (scenario_type in ("historical", "current") and destination.verification_status == "unverified")


def bind_destinations(
    destinations: Iterable[Destination], nodes: dict[Position, str | None], scenario_type: ScenarioType,
    selected_id: str | None = None,
) -> tuple[dict[str, Destination], bool]:
    destinations = tuple(destinations)
    if len({item.destination_id for item in destinations}) != len(destinations):
        return {}, True
    goals: dict[str, Destination] = {}
    unresolved = False
    for item in sorted(destinations, key=lambda destination: destination.destination_id):
        if (selected_id is not None and item.destination_id != selected_id) or not eligible_destination(item, scenario_type):
            continue
        node = nodes.get(item.position.coordinates)
        if node is None:
            unresolved = True
        else:
            goals.setdefault(node, item)
    return goals, unresolved
