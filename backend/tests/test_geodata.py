import hashlib
import io
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.geodata import cache
from app.geodata import overpass
from app.geodata.models import Bounds, HazardInputs, Point, RoadEdge
from app.geodata.osm import allows_driving, allows_walking, edges_for_way
from app.geodata.prepare import prepare_demo
from app.scenarios import load_demo, load_hazard_inputs, load_scenarios


@pytest.mark.parametrize(
    "bounds",
    [[30, 51, 20, 52], [20, 52, 30, 51], [-181, 10, 30, 51], [20, 10, 30, 91]],
)
def test_invalid_bounds(bounds: list[float]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(Bounds).validate_python(bounds)


def test_point_bounds_and_dimensions() -> None:
    assert Point(type="Point", coordinates=(30.2, 51.4)).coordinates == (30.2, 51.4)
    for coordinates in ((30.2, 95), (190, 51.4), (30.2, 51.4, 5)):
        with pytest.raises(ValidationError):
            Point.model_validate({"type": "Point", "coordinates": coordinates})


def test_demo_roads_carry_both_modes() -> None:
    edges = load_demo().inputs.road_network.edges
    assert len(edges) == 3 and all(edge.modes == {"driving", "walking"} for edge in edges)
    assert all(edge.walking_time_s == round(edge.length_m / 1.2, 3) for edge in edges)
    assert all(allows_driving(edge) and allows_walking(edge) for edge in edges)


def test_prepared_demo(tmp_path: Path) -> None:
    output = prepare_demo(tmp_path)
    assert output.is_file()
    inputs = load_hazard_inputs("scenario_demo_01", tmp_path)
    assert inputs.metric_crs == "EPSG:32635"
    assert inputs.wind.wind_from_deg == 270
    assert inputs.observations[0].observation_type == "synthetic_ignition"
    assert len(inputs.road_network.edges) == 3


def test_incomplete_observed_data_is_not_replaced(tmp_path: Path) -> None:
    prepared = tmp_path / "prepared" / "emsr435"
    prepared.mkdir(parents=True)
    (prepared / "scenario.json").write_text('{"inputs":{"scenario_id":"emsr435"}}', encoding="utf-8")
    scenarios = load_scenarios(tmp_path)
    assert list(scenarios) == ["scenario_demo_01", "scenario_emsr435"]
    assert scenarios["scenario_emsr435"].inputs.scenario_type == "historical"
    with pytest.raises(FileNotFoundError, match="emsr435"):
        load_hazard_inputs("emsr435", tmp_path)


def test_cutoff_rejects_unknown_or_late_availability() -> None:
    demo = load_demo().inputs
    latest = demo.forecast_reference_time + timedelta(seconds=1)
    for received in (None, latest):
        data = demo.model_dump()
        data["observations"][0]["received_at"] = received
        with pytest.raises(ValidationError, match="at the cutoff"):
            HazardInputs.model_validate(data)
        data = demo.model_dump()
        data["sources"][0]["available_at"] = received
        with pytest.raises(ValidationError, match="at the cutoff"):
            HazardInputs.model_validate(data)


def test_real_scenario_rejects_synthetic_inputs() -> None:
    data = load_demo().inputs.model_dump()
    data["scenario_type"] = "historical"
    with pytest.raises(ValidationError, match="cannot use synthetic inputs"):
        HazardInputs.model_validate(data)


def test_missing_network_and_observation_outside_aoi() -> None:
    data = load_demo().inputs.model_dump()
    data["observations"][0]["geometry"]["coordinates"] = (60, 70)
    with pytest.raises(ValidationError, match="outside the scenario bounds"):
        HazardInputs.model_validate(data)
    data = load_demo().inputs.model_dump()
    del data["road_network"]
    with pytest.raises(ValidationError, match="road_network"):
        HazardInputs.model_validate(data)


def test_directed_roads_and_maxspeed() -> None:
    nodes = {1: (0, 0), 2: (0, 0.01), 3: (0, 0.02)}

    def project(x: float, y: float) -> tuple[float, float]:
        return (x * 10_000, y * 10_000)

    reverse = edges_for_way(5, [1, 2, 3], nodes, {"highway": "primary", "oneway": "-1", "maxspeed": "18"}, project)
    reverse = [road for road in reverse if allows_driving(road)]
    assert [road.from_node_id for road in reverse] == ["osm_2", "osm_3"]
    assert [road.to_node_id for road in reverse] == ["osm_1", "osm_2"]
    assert reverse[0].length_m == 100
    assert reverse[0].speed_m_s == 5
    assert reverse[0].travel_time_s == 20
    assert reverse[0].speed_basis == "osm_maxspeed"
    denied = edges_for_way(5, [1, 2], nodes, {"highway": "primary", "motor_vehicle": "private"}, project)
    assert not any(allows_driving(edge) for edge in denied)
    both = edges_for_way(5, [1, 2], nodes, {"highway": "residential"}, project)
    assert [edge.to_node_id for edge in both] == ["osm_2", "osm_1"]


def _edge(**changes) -> dict:
    data = {
        "edge_id": "e", "from_node_id": "a", "to_node_id": "b", "coordinates": ((0, 0), (0, 0.001)),
        "length_m": 120, "speed_m_s": 10, "travel_time_s": 12, "speed_basis": "synthetic",
    }
    return {**data, **changes}


def test_edge_modes_and_walking_time_validation() -> None:
    plain = RoadEdge.model_validate(_edge())
    assert plain.modes == {"driving"} and plain.walking_time_s is None
    assert plain.model_dump(mode="json")["modes"] == ["driving"]
    assert allows_driving(plain) and not allows_walking(plain)
    with pytest.raises(ValidationError, match="walking_time_s"):
        RoadEdge.model_validate(_edge(modes=["walking"]))
    with pytest.raises(ValidationError):
        RoadEdge.model_validate(_edge(modes=["walking"], walking_time_s=0))
    with pytest.raises(ValidationError):
        RoadEdge.model_validate(_edge(modes=[]))
    with pytest.raises(ValidationError):
        RoadEdge.model_validate(_edge(modes=["cycling"]))
    both = RoadEdge.model_validate(_edge(modes=["walking", "driving"], walking_time_s=100))
    assert both.model_dump(mode="json")["modes"] == ["driving", "walking"]
    assert RoadEdge.model_validate_json(both.model_dump_json()) == both
    assert allows_driving(both) and allows_walking(both)
    walker = RoadEdge.model_validate(_edge(modes=["walking"], walking_time_s=100, tags={"highway": "footway"}))
    assert allows_walking(walker) and not allows_driving(walker)
    assert not allows_walking(walker.model_copy(update={"tags": {"highway": "footway", "foot": "no"}}))


def _modes(edges) -> dict[str, frozenset[str]]:
    return {edge.edge_id: edge.modes for edge in edges}


def test_walking_conversion_rules() -> None:
    nodes = {1: (0, 0), 2: (0, 0.01)}

    def project(x: float, y: float) -> tuple[float, float]:
        return (x * 10_000, y * 10_000)

    oneway = edges_for_way(7, [1, 2], nodes, {"highway": "primary", "oneway": "yes"}, project)
    assert _modes(oneway) == {"osm_7_0_forward": {"driving", "walking"}, "osm_7_0_backward": {"walking"}}
    forward, backward = sorted(oneway, key=lambda edge: edge.edge_id, reverse=True)
    assert forward.travel_time_s == 100 / (65 / 3.6) and forward.walking_time_s == 100 / 1.2
    assert backward.walking_time_s == backward.travel_time_s == 100 / 1.2 and backward.speed_m_s == 1.2
    assert allows_driving(forward) and allows_walking(forward)
    assert allows_walking(backward) and not allows_driving(backward)

    footway = edges_for_way(8, [1, 2], nodes, {"highway": "footway"}, project)
    assert _modes(footway) == {"osm_8_0_forward": {"walking"}, "osm_8_0_backward": {"walking"}}
    assert all(allows_walking(edge) and not allows_driving(edge) for edge in footway)
    assert {edge.walking_time_s for edge in edges_for_way(9, [1, 2], nodes, {"highway": "track"}, project)} == {100.0}
    assert {edge.walking_time_s for edge in edges_for_way(9, [1, 2], nodes, {"highway": "steps"}, project)} == {200.0}

    motorway = edges_for_way(10, [1, 2], nodes, {"highway": "motorway"}, project)
    assert _modes(motorway) == {"osm_10_0_forward": {"driving"}}
    assert not any(allows_walking(edge) for edge in motorway)
    motorroad = edges_for_way(11, [1, 2], nodes, {"highway": "trunk", "motorroad": "yes"}, project)
    assert all(edge.modes == {"driving"} for edge in motorroad) and len(motorroad) == 2
    trunk = edges_for_way(11, [1, 2], nodes, {"highway": "trunk"}, project)
    assert all(edge.modes == {"driving", "walking"} for edge in trunk)

    no_foot = edges_for_way(12, [1, 2], nodes, {"highway": "residential", "foot": "no"}, project)
    assert all(edge.modes == {"driving"} for edge in no_foot) and len(no_foot) == 2
    private = edges_for_way(13, [1, 2], nodes, {"highway": "footway", "access": "private"}, project)
    assert private == []
    foot_only = edges_for_way(14, [1, 2], nodes, {"highway": "service", "access": "no", "foot": "yes"}, project)
    assert all(edge.modes == {"walking"} for edge in foot_only) and len(foot_only) == 2
    assert edges_for_way(15, [1, 2], nodes, {"highway": "cycleway"}, project) == []
    assert len(edges_for_way(15, [1, 2], nodes, {"highway": "cycleway", "foot": "designated"}, project)) == 2
    assert edges_for_way(16, [1, 2], nodes, {"highway": "footway", "foot:conditional": "no @ (dusk-dawn)"}, project) == []
    one_way_foot = edges_for_way(17, [1, 2], nodes, {"highway": "footway", "oneway:foot": "yes"}, project)
    assert _modes(one_way_foot) == {"osm_17_0_forward": {"walking"}}
    assert edges_for_way(18, [1, 2], nodes, {"highway": "pedestrian", "area": "yes"}, project) == []


def _overpass_elements() -> list[dict]:
    """Car road 1-2-3-4 with a gate at 3, a footway 2-5-6 joining it, and a footway island 7-8."""
    positions = {1: (30.01, 50.01), 2: (30.02, 50.01), 3: (30.03, 50.01), 4: (30.04, 50.01),
                 5: (30.02, 50.02), 6: (30.03, 50.03), 7: (30.06, 50.06), 8: (30.07, 50.06)}
    nodes = [{"type": "node", "id": key, "lon": lon, "lat": lat} for key, (lon, lat) in positions.items()]
    nodes[2]["tags"] = {"barrier": "gate"}
    return [
        *nodes,
        {"type": "way", "id": 100, "nodes": [1, 2, 3, 4], "tags": {"highway": "residential", "oneway": "yes", "name": "x"}},
        {"type": "way", "id": 200, "nodes": [2, 5, 6], "tags": {"highway": "footway"}},
        {"type": "way", "id": 300, "nodes": [7, 8], "tags": {"highway": "path"}},
    ]


def test_overpass_walking_graph() -> None:
    edges, nodes = overpass.road_edges(_overpass_elements(), (30.0, 50.0, 30.1, 50.1), "EPSG:32636")
    by_id = _modes(edges)
    # The car road splits at the footway junction (node 2) and around the gate (node 3), which cars cannot pass.
    assert by_id == {
        "osm_100_0_forward": {"driving", "walking"}, "osm_100_0_backward": {"walking"},
        "osm_100_1_forward": {"walking"}, "osm_100_1_backward": {"walking"},
        "osm_200_0_forward": {"walking"}, "osm_200_0_backward": {"walking"},
    }
    assert overpass.driving_node_ids(edges) == {"osm_1", "osm_2"}
    assert {edge.tags.get("name") for edge in edges} == {None}  # only routing tags are kept
    walker = next(edge for edge in edges if edge.edge_id == "osm_100_1_forward")
    assert walker.travel_time_s == walker.walking_time_s and walker.speed_m_s == 1.2
    assert all(abs(edge.walking_time_s - edge.length_m / 1.2) < 0.01 for edge in edges)
    network = overpass.road_network(edges, nodes, "osm_test")
    assert [node.node_id for node in network.nodes] == ["osm_1", "osm_2", "osm_4", "osm_6"]
    # Pedestrian-only classes can be left out; the car road stays walkable.
    car_only, _ = overpass.road_edges(_overpass_elements(), (30.0, 50.0, 30.1, 50.1), "EPSG:32636", overpass.DRIVING_HIGHWAYS)
    assert {edge.tags["highway"] for edge in car_only} == {"residential"}


def test_walking_ways_far_from_the_car_graph_are_dropped() -> None:
    elements = _overpass_elements()
    edges, _ = overpass.road_edges(elements, (30.0, 50.0, 30.1, 50.1), "EPSG:32636")
    assert not any(edge.osm_way_id == 300 for edge in edges)
    # A one-way car road island (one driving edge) joined to the kept car graph (now two driving edges) only on foot
    # keeps its walking part.
    elements[-3]["tags"] = {"highway": "residential"}
    elements += [
        {"type": "node", "id": 9, "lon": 30.05, "lat": 50.03},
        {"type": "way", "id": 400, "nodes": [9, 6], "tags": {"highway": "service", "oneway": "-1"}},
    ]
    edges, _ = overpass.road_edges(elements, (30.0, 50.0, 30.1, 50.1), "EPSG:32636")
    assert {edge.edge_id for edge in edges if "driving" in edge.modes} == {"osm_100_0_forward", "osm_100_0_backward"}
    island = [edge for edge in edges if edge.osm_way_id == 400]
    assert len(island) == 2 and all(edge.modes == {"walking"} and not allows_driving(edge) for edge in island)
    assert all(edge.travel_time_s == edge.walking_time_s for edge in island)


def test_verified_download_is_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"test payload"
    calls = []

    def open_source(request, timeout):
        calls.append(request.full_url)
        return io.BytesIO(payload)

    monkeypatch.setattr(cache, "urlopen", open_source)
    path = tmp_path / "raw" / "example"
    url = "https://example.invalid/test"
    digest = hashlib.sha256(payload).hexdigest()
    first = cache.fetch(url, path, size=len(payload), sha256=digest)
    assert first == cache.fetch(url, path, size=len(payload), sha256=digest)
    assert calls == [url]
    assert path.read_bytes() == payload
    with pytest.raises(ValueError, match="verification"):
        cache.fetch(url, tmp_path / "invalid", size=len(payload), sha256="a" * 64)
    assert not (tmp_path / "invalid").exists()
