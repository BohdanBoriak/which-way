"""Walking safe points, the walking length cap and the minimum distance from the fire (contract v0.5 sections 1, 2, 5)."""

import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import shapely
from fastapi.testclient import TestClient
from pyproj import Transformer

from app.engines.contracts import RoadClockEdge
from app.engines.destination_safety import classify_destinations
from app.forecasts.repository import ForecastRepository
from app.geodata.models import RoadEdge, RoadNetwork, RoadNode
from app.geodata.osm import WALKING_SPEED_M_S, allows_walking
from app.main import create_app
from app.routes import RouteFound, RouteRequest, RouteUnavailable, evaluate_route, walking_too_far_reason
from app.route_summary import FireArea, FireIndex
from app.safe_points import WalkingRules, fire_distances_m, safe_points
from app.scenarios import Destination, load_demo
from test_forecast_inputs import incident
from test_road_clock_integration import submit, terminal  # noqa: F401
from test_routes_api import check_route_response, request_for


# A north-south chain n0..n8 with 1 km between nodes; the fire is a point at n0, so node k is k km from it.
STEP_DEG = 1000 / 110_574.0
CHAIN = {f"n{k}": (30.0, 50.0 + k * STEP_DEG) for k in range(9)}
BOTH = frozenset({"driving", "walking"})
CRS = "EPSG:32636"
REFERENCE = datetime(2026, 11, 29, 12, tzinfo=UTC)


def chain_network() -> RoadNetwork:
    edges = []
    for k in range(8):
        for start, end in ((k, k + 1), (k + 1, k)):
            edges.append(RoadEdge(
                edge_id=f"e{start}_{end}", from_node_id=f"n{start}", to_node_id=f"n{end}",
                coordinates=(CHAIN[f"n{start}"], CHAIN[f"n{end}"]), length_m=1000.0, speed_m_s=10.0,
                travel_time_s=100.0, speed_basis="synthetic", modes=BOTH, walking_time_s=1000 / WALKING_SPEED_M_S,
            ))
    return RoadNetwork(
        source_id="test_roads", nodes=tuple(RoadNode(node_id=key, position=value) for key, value in CHAIN.items()),
        edges=tuple(edges),
    )


def chain_clock(burning_segments: int):
    """Edges of the first burning_segments segments are predicted affected late (passable); the rest are clear."""
    network = chain_network()
    exposures = []
    for edge in network.edges:
        segment = min(int(edge.from_node_id[1:]), int(edge.to_node_id[1:]))
        if segment < burning_segments:
            exposures.append(RoadClockEdge(edge.edge_id, "predicted_affected", None, None, 10_000.0, 10_030.0))
        else:
            exposures.append(RoadClockEdge(edge.edge_id, "not_affected_within_horizon", None, None))
    destination = Destination(
        destination_id="destination_far", name="Far village", position={"type": "Point", "coordinates": CHAIN["n8"]},
        source="test_places", provenance="synthetic", verification_status="demonstration",
    )
    inputs = SimpleNamespace(scenario_type="synthetic", observations=(), metric_crs=CRS)
    snapshot = SimpleNamespace(inputs=inputs, destinations=(destination,))
    return SimpleNamespace(
        forecast_id=f"forecast_chain_{burning_segments}", snapshot=snapshot, edges=tuple(exposures), graph=network,
        reference_time=REFERENCE, horizon_s=10_800,
    )


_CHAIN_FIRES: dict[str, FireArea] = {}


def chain_fire(forecast_id: str) -> FireArea:
    if forecast_id not in _CHAIN_FIRES:
        transformer = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
        geometry = shapely.Point(*transformer.transform(*CHAIN["n0"]))
        shapely.prepare(geometry)
        _CHAIN_FIRES[forecast_id] = FireArea(CRS, geometry)
    return _CHAIN_FIRES[forecast_id]


def chain_route(clock, mode="walking", *, departure="2026-11-29T12:00:00Z", rules=WalkingRules(), **changes):
    command = RouteRequest(
        incident_id="incident_chain", forecast_id=clock.forecast_id,
        origin={"type": "Point", "coordinates": CHAIN["n1"]}, departure_time=departure, travel_mode=mode, **changes,
    )
    return evaluate_route(command, clock, 60.0, walking=rules, fire=chain_fire(clock.forecast_id))


def codes(result):
    return [item.code for item in result.risk.reasons]


def test_safe_points_need_clear_surroundings_and_distance_from_fire():
    clock = chain_clock(2)  # edges n0-n1 and n1-n2 burn
    fire = chain_fire(clock.forecast_id)
    found = safe_points(clock, fire, 1000.0)
    # n1 and n2 touch burning edges; n3 is 2 km from them (outside 500 m) and 3 km from the fire.
    assert sorted(found) == [f"n{k}" for k in range(3, 9)]
    assert found["n3"] == pytest.approx(3000, rel=0.01)
    assert sorted(safe_points(clock, fire, 4500.0)) == ["n5", "n6", "n7", "n8"]
    bulk = classify_destinations(clock.graph, clock.edges, CHAIN)
    assert all(bulk[node].status == "safe_within_horizon" for node in found)


def test_walking_goes_to_the_nearest_safe_point_and_driving_is_unchanged():
    clock = chain_clock(2)
    walking = chain_route(clock)
    assert isinstance(walking, RouteFound), walking
    assert walking.destination.kind == "safe_point" and walking.destination.destination_id == "safe_point_n3"
    assert walking.destination.name in ("Safe point · 3.0 km from the fire", "Safe point · 2.9 km from the fire")
    assert walking.destination.position.coordinates == walking.geometry.coordinates[-1]
    assert (walking.destination.provenance, walking.destination.verification_status) == ("synthetic", "demonstration")
    assert walking.distance_m == 2000.0
    assert codes(walking) == ["outside_modeled_spread", "safe_point_destination"]
    assert walking.risk.level == "safe"
    payload = walking.model_dump(mode="json", exclude_none=True)
    assert payload["destination"]["kind"] == "safe_point"

    driving = chain_route(clock, "driving")
    assert isinstance(driving, RouteFound) and driving.destination.destination_id == "destination_far"
    assert driving.destination.kind is None and "kind" not in driving.model_dump(mode="json", exclude_none=True)["destination"]
    assert driving.distance_m == 7000.0

    # A requested destination keeps the named place for walking too.
    named = chain_route(clock, destination_id="destination_far")
    assert isinstance(named, RouteUnavailable) and codes(named) == ["walking_too_far"]


def test_minimum_distance_from_the_fire_is_respected():
    clock = chain_clock(2)
    walking = chain_route(clock, rules=WalkingRules(min_fire_m=4500.0))
    assert isinstance(walking, RouteFound) and walking.destination.destination_id == "safe_point_n5"
    assert walking.distance_m == 4000.0


def test_nearest_safe_point_six_km_away_is_walking_too_far():
    clock = chain_clock(6)  # first safe node is n7, 6 km from the origin n1
    walking = chain_route(clock)
    assert isinstance(walking, RouteUnavailable), walking
    assert walking.status == "no_route"
    assert walking.reason == "No safe point within 5 km on foot. Driving may be needed." == walking_too_far_reason(5000)
    assert walking.risk.level == "caution"
    assert [item.model_dump(exclude_none=True) for item in walking.risk.reasons] == [
        {"code": "walking_too_far", "severity": "caution", "message": walking.reason},
    ]
    # The configured cap is used in the reason, and a larger cap reaches n7.
    longer = chain_route(clock, rules=WalkingRules(max_m=8000.0))
    assert isinstance(longer, RouteFound) and longer.destination.destination_id == "safe_point_n7"
    assert walking_too_far_reason(2500) == "No safe point within 2.5 km on foot. Driving may be needed."
    assert isinstance(chain_route(clock, "driving"), RouteFound)


def test_a_start_that_is_already_a_safe_point_is_told_so():
    clock = chain_clock(0)  # nothing burns on the roads, so the origin n1 itself qualifies as a safe point
    result = chain_route(clock)
    assert isinstance(result, RouteUnavailable) and result.status == "already_safe", result
    assert result.reason.startswith("You are already outside the modeled fire area")
    assert result.risk.level == "safe" and codes(result) == ["already_outside_fire"]
    assert isinstance(chain_route(clock, "driving"), RouteFound)  # driving is unchanged


def test_horizon_limit_within_walking_distance_stays_insufficient_data():
    clock = chain_clock(1)  # edge n0-n1 burns, so the origin n1 is not a safe point; the nearest one is close by
    assert isinstance(chain_route(clock), RouteFound)
    late = chain_route(clock, departure="2026-11-29T14:50:00Z")  # 10 min before the horizon; too short to arrive
    assert isinstance(late, RouteUnavailable) and late.status == "insufficient_data", late
    assert codes(late) == ["insufficient_data"]


def test_without_fire_geometry_walking_uses_named_places_only():
    clock = chain_clock(2)
    command = RouteRequest(
        incident_id="incident_chain", forecast_id=clock.forecast_id,
        origin={"type": "Point", "coordinates": CHAIN["n1"]}, departure_time="2026-11-29T12:00:00Z",
        travel_mode="walking",
    )
    result = evaluate_route(command, clock, 60.0, walking=WalkingRules(max_m=8000.0))
    assert isinstance(result, RouteFound) and result.destination.destination_id == "destination_far"


@pytest.fixture
def demo(tmp_path, terminal, monkeypatch):  # noqa: F811
    """The synthetic demo with a walking-only path leading 1 km south of the start, away from the fire."""
    scenario = load_demo()
    network = scenario.inputs.road_network
    south = {"demo_path_1": (24.006, 49.004), "demo_path_2": (24.006, 49.001)}
    positions = {node.node_id: node.position for node in network.nodes} | south
    extra = []
    for start, end in (("demo_node_1", "demo_path_1"), ("demo_path_1", "demo_path_2")):
        for a, b in ((start, end), (end, start)):
            extra.append(RoadEdge(
                edge_id=f"walk_{a}_{b}", from_node_id=a, to_node_id=b, coordinates=(positions[a], positions[b]),
                length_m=667.0, speed_m_s=WALKING_SPEED_M_S, travel_time_s=667 / WALKING_SPEED_M_S,
                speed_basis="synthetic", modes=frozenset({"walking"}), walking_time_s=667 / WALKING_SPEED_M_S,
                tags={"highway": "footway"},
            ))
    network = network.model_copy(update={
        "nodes": (*network.nodes, *(RoadNode(node_id=key, position=value) for key, value in south.items())),
        "edges": (*network.edges, *extra),
    })
    inputs = scenario.inputs.model_copy(update={"road_network": network})
    catalog = {"scenario_demo_01": scenario.model_copy(update={"inputs": inputs})}
    monkeypatch.setattr("app.main.load_scenarios", lambda _: catalog)

    def run(**env):
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        client = TestClient(create_app(tmp_path / f"private{len(env)}", artifacts=tmp_path / f"public{len(env)}"))
        client.__enter__()
        incident_id = incident(client)
        completed = submit(client, incident_id, terminal).json()
        assert completed["status"] == "completed", completed
        return client, incident_id, completed["forecast_id"]

    clients = []

    def started(**env):
        clients.append(run(**env))
        return clients[-1]

    yield started
    for client, _, _ in clients:
        client.__exit__(None, None, None)


def test_api_walking_route_to_a_safe_point_validates_against_the_contract(demo, check_openapi):
    client, incident_id, forecast_id = demo()
    assert all(allows_walking(edge) for edge in load_demo().inputs.road_network.edges)
    command = request_for(incident_id, forecast_id, travel_mode="walking")
    response = client.post("/api/routes", json=command)
    check_route_response(client, response, check_openapi, request=command)
    body = response.json()
    assert body["status"] == "route_found", body
    assert body["destination"]["kind"] == "safe_point"
    assert body["destination"]["destination_id"].startswith("safe_point_demo_path_")
    assert body["destination"]["position"]["coordinates"] == body["geometry"]["coordinates"][-1]
    assert body["distance_m"] <= 5000
    assert "safe_point_destination" in [item["code"] for item in body["risk"]["reasons"]]

    driving = client.post("/api/routes", json=request_for(incident_id, forecast_id)).json()
    assert driving["status"] == "route_found" and driving["destination"]["destination_id"] == "destination_demo_01"
    assert "kind" not in driving["destination"]

    options = {key: value for key, value in command.items() if key != "travel_mode"}
    response = client.post("/api/routes/options", json=options)
    check_openapi(client, response, "/api/routes/options", "calculateRouteOptions", request=options)
    assert response.json()["walking"] == body and response.json()["driving"] == driving
    # A safe point is not a published destination and cannot be requested.
    missing = client.post("/api/routes", json={**command, "destination_id": body["destination"]["destination_id"]})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "destination_not_found"


def test_api_walking_too_far_with_a_short_configured_cap(demo, check_openapi):
    client, incident_id, forecast_id = demo(WHICH_WAY_WALK_MAX_M="500")
    command = request_for(incident_id, forecast_id, travel_mode="walking")
    response = client.post("/api/routes", json=command)
    check_route_response(client, response, check_openapi, request=command)
    body = response.json()
    assert body["status"] == "no_route", body
    assert body["reason"] == "No safe point within 0.5 km on foot. Driving may be needed."
    assert body["risk"]["reasons"][0] == {"code": "walking_too_far", "severity": "caution", "message": body["reason"]}


@pytest.mark.parametrize(("name", "value"), [("WHICH_WAY_WALK_MAX_M", "499"), ("WHICH_WAY_WALK_MAX_M", "20001"),
                                             ("WHICH_WAY_WALK_MIN_FIRE_M", "-1"), ("WHICH_WAY_WALK_MIN_FIRE_M", "nan")])
def test_walking_configuration_is_validated(name, value, monkeypatch, tmp_path):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        create_app(tmp_path / "private", artifacts=tmp_path / "public")


START_IDS = ("start_emsr435_novoshepelychi", "start_emsr435_kopachi", "start_emsr435_yaniv")


def test_emsr435_walking_outcomes_and_speed(tmp_path, check_openapi, capsys):
    public = tmp_path / "public"
    with TestClient(create_app(tmp_path / "private", artifacts=public)) as client:
        detail = client.get("/api/scenarios/scenario_emsr435").json()
        option = next(item for item in detail["initial_observations"] if item["observation_id"].startswith("emsr435_flame"))
        created = client.post("/api/incidents", json={"scenario_id": "scenario_emsr435"}).json()
        accepted = client.post(f"/api/incidents/{created['incident_id']}/forecasts", json={
            "initial_observation": {
                "kind": "catalog_observation", "observation_id": option["observation_id"], "source_id": option["source_id"],
            },
            "forecast_reference_time": detail["reference_time"], "forecast_horizon_s": 10800, "forecast_step_s": 1800,
        })
        forecast_id = accepted.json()["forecast_id"]
        deadline = time.monotonic() + 180
        while (status := client.get(f"/api/forecasts/{forecast_id}").json())["status"] not in ("completed", "failed"):
            assert time.monotonic() < deadline
            time.sleep(0.25)
        assert status["status"] == "completed", status

        starts = {item["id"]: item for item in detail["demonstration_start_positions"]}
        assert set(START_IDS) <= starts.keys()
        outcomes, timings = {}, {}
        for identifier in START_IDS:
            body = {
                "incident_id": created["incident_id"], "forecast_id": forecast_id, "origin": starts[identifier]["position"],
                "departure_time": detail["reference_time"],
            }
            began = time.perf_counter()
            response = client.post("/api/routes/options", json=body)
            timings[identifier] = time.perf_counter() - began
            check_openapi(client, response, "/api/routes/options", "calculateRouteOptions", request=body)
            outcomes[identifier] = response.json()
        with capsys.disabled():
            for identifier, result in outcomes.items():
                walk = result["walking"]
                print(f"\n{identifier}: {timings[identifier]:.2f}s driving={result['driving']['status']} walking="
                      f"{walk['status']} {walk.get('destination', {}).get('name', walk.get('reason'))} "
                      f"{walk.get('distance_m', '')} {[item['code'] for item in walk['risk']['reasons']]}")
        for result in outcomes.values():
            walk = result["walking"]
            assert walk["status"] in ("route_found", "no_route", "already_safe"), walk
            if walk["status"] == "route_found":
                assert walk["distance_m"] <= 5000
                assert walk["destination"]["position"]["coordinates"] == walk["geometry"]["coordinates"][-1]
                if walk["destination"].get("kind") == "safe_point":
                    assert walk["destination"]["provenance"] == "observed"
                    assert walk["destination"]["verification_status"] == "unverified"
        # Novoshepelychi is already about 12.5 km from the fire and outside the modeled spread.
        assert outcomes["start_emsr435_novoshepelychi"]["walking"]["status"] == "already_safe"
        # The first request also validates and caches the sealed Road Clock (about 5 s, unchanged by walking);
        # with it cached, an options request including the safe-point search stays well under 3 s.
        began = time.perf_counter()
        client.post("/api/routes/options", json=body)
        assert time.perf_counter() - began < 3.0

        # The bulk safe-point classification agrees with the per-destination classification.
        clock = ForecastRepository(tmp_path / "private" / "incidents.sqlite3").load_road_clock(forecast_id)
        fire = FireIndex(public).fire(clock)
        assert fire is not None
        found = safe_points(clock, fire, 1000.0)
        assert found
        walkable = sorted({edge.from_node_id for edge in clock.graph.edges if allows_walking(edge)})
        sample = walkable[::7]
        reference = classify_destinations(clock.graph, clock.edges, sample)
        distances = dict(zip(sample, fire_distances_m(fire, [
            next(node.position for node in clock.graph.nodes if node.node_id == item) for item in sample
        ])))
        expected = {node for node in sample if reference[node].status == "safe_within_horizon" and distances[node] >= 1000}
        assert {node for node in sample if node in found} == expected
        json.dumps(found)
