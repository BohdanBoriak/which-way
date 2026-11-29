"""Walking as an alternative travel mode: engine, origin attachment, deadlines and the public route API."""

from datetime import UTC, datetime
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app.engines.contracts import RoadClockEdge
from app.engines.deadlines import latest_departures
from app.engines.origin import attach_origin
from app.engines.routing import RoutePath, earliest_route, mode_transitions, supports_mode
from app.geodata.models import RoadEdge, RoadNetwork, RoadNode
from app.geodata.osm import WALKING_SPEED_M_S, allows_driving, allows_walking
from app.main import create_app
from app.routes import MODE_NOT_SUPPORTED, WALKING_TIMES_WARNING, RouteRequest
from app.scenarios import load_demo
from test_forecast_inputs import incident
from test_road_clock_integration import submit, terminal  # noqa: F401
from test_routes_api import DESTINATION, check_route_response, live, request_for  # noqa: F401


POSITIONS = {
    "A": (24.001, 49.001),
    "B": (24.002, 49.002),
    "C": (24.003, 49.003),
    "D": (24.004, 49.004),
}
BOTH = frozenset({"driving", "walking"})
WALK = frozenset({"walking"})
DRIVE = frozenset({"driving"})


def edge(edge_id, start, end, *, drive=10.0, walk=None, modes=DRIVE):
    return RoadEdge(
        edge_id=edge_id, from_node_id=start, to_node_id=end, length_m=100, speed_m_s=10,
        travel_time_s=drive, speed_basis="synthetic", coordinates=(POSITIONS[start], POSITIONS[end]),
        modes=modes, walking_time_s=walk,
    )


def graph(*edges):
    return RoadNetwork(
        source_id="test_roads",
        nodes=tuple(RoadNode(node_id=key, position=position) for key, position in POSITIONS.items()),
        edges=edges,
    )


def clear(network):
    return tuple(RoadClockEdge(item.edge_id, "not_affected_within_horizon", None, None) for item in network.edges)


def affected(edge_id, lower):
    return RoadClockEdge(edge_id, "predicted_affected", None, None, lower, lower + 30)


def route(network, exposures, mode, *, departure=0, horizon=1000, margin=60):
    return earliest_route(network, exposures, "A", {"D"}, Fraction(departure), horizon, margin, mode)


def test_interface_defaults_keep_old_edges_driving_only():
    old = edge("ad", "A", "D")
    assert old.modes == DRIVE and old.walking_time_s is None
    assert allows_driving(old) and not allows_walking(old)
    path = edge("ad", "A", "D", walk=80, modes=WALK)
    assert allows_walking(path) and not allows_driving(path)
    with pytest.raises(ValueError):
        edge("ad", "A", "D", modes=WALK)
    assert WALKING_SPEED_M_S == 1.2


def test_walkers_take_a_footpath_shortcut_cars_cannot_use():
    network = graph(
        edge("ab", "A", "B", drive=10, walk=120, modes=BOTH), edge("bd", "B", "D", drive=10, walk=120, modes=BOTH),
        edge("ad_path", "A", "D", walk=50, modes=WALK),
    )
    driving = route(network, clear(network), "driving")
    walking = route(network, clear(network), "walking")
    assert isinstance(driving, RoutePath) and driving.edge_ids == ("ab", "bd") and driving.duration_s == 20
    assert isinstance(walking, RoutePath) and walking.edge_ids == ("ad_path",) and walking.duration_s == 50
    assert route(network, clear(network), "driving") == driving  # default mode is driving
    assert earliest_route(network, clear(network), "A", {"D"}, Fraction(0), 1000, 60) == driving


def test_slower_walking_meets_a_deadline_driving_still_clears():
    network = graph(edge("ad", "A", "D", drive=10, walk=100, modes=BOTH))
    # Hazard at 100 s with a 60 s margin: driving exits at 10 < 40, walking at 100 >= 40.
    exposures = (affected("ad", 100.0),)
    driving = route(network, exposures, "driving")
    assert isinstance(driving, RoutePath) and driving.minimum_margin_s == 90
    assert route(network, exposures, "walking") == "no_route"
    # The same configured margin applies: a later hazard lets the walker through with a 60+ s gap.
    walking = route(network, (affected("ad", 161.0),), "walking")
    assert isinstance(walking, RoutePath) and walking.minimum_margin_s == 61


def test_a_path_stays_open_when_the_car_road_is_closed():
    network = graph(edge("ad_road", "A", "D", drive=10), edge("ad_path", "A", "D", walk=300, modes=WALK))
    exposures = (RoadClockEdge("ad_road", "already_affected", None, None), clear(network)[1])
    assert route(network, exposures, "driving") == "no_route"
    walking = route(network, exposures, "walking")
    assert isinstance(walking, RoutePath) and walking.edge_ids == ("ad_path",)
    burned = (RoadClockEdge("ad_road", "not_affected_within_horizon", None, None, burned_area_restricted=True),
              exposures[1])
    assert route(network, burned, "driving") == "no_route"
    assert isinstance(route(network, burned, "walking"), RoutePath)


def test_restrictions_and_exposures_apply_to_walking_too():
    network = graph(edge("ad", "A", "D", walk=100, modes=BOTH))
    assert route(network, (RoadClockEdge("ad", "already_affected", None, None),), "walking") == "no_route"
    assert route(network, (RoadClockEdge("ad", "unknown", None, None),), "walking") == "insufficient_data"
    assert route(network, clear(network), "walking", horizon=99) == "insufficient_data"
    assert mode_transitions(network, (), 60, "walking") is None


def test_supports_mode_is_false_for_graphs_prepared_before_walking():
    old = graph(edge("ad", "A", "D"))
    assert supports_mode(old, "driving") and not supports_mode(old, "walking")
    assert route(old, clear(old), "walking") == "no_route"


def test_origin_attaches_to_the_nearest_node_usable_by_the_mode():
    network = graph(edge("ad_path", "A", "D", walk=50, modes=WALK), edge("bd", "B", "D"))
    near_a = (24.0011, 49.0011)
    walking = attach_origin(network, clear(network), "EPSG:32635", near_a, Fraction(0), 1500, "walking")
    driving = attach_origin(network, clear(network), "EPSG:32635", near_a, Fraction(0), 1500, "driving")
    assert walking.node_id == "A" and driving.node_id == "B"
    assert driving.distance_m > walking.distance_m
    assert attach_origin(network, clear(network), "EPSG:32635", near_a, Fraction(0), 1500) == driving
    old = graph(edge("bd", "B", "D"))
    assert attach_origin(old, clear(old), "EPSG:32635", near_a, Fraction(0), 1500, "walking") is None


def test_published_deadlines_stay_driving_only():
    network = graph(edge("ad_path", "A", "D", walk=50, modes=WALK), edge("bd", "B", "D"))
    deadlines = {item.node_id: item for item in latest_departures(
        network, clear(network), {"D"}, datetime(2026, 11, 27, 12, tzinfo=UTC), 600, 60,
    )}
    assert deadlines["B"].status == "deadline_known"
    assert deadlines["A"].status == "no_route"


@pytest.fixture
def walkable(tmp_path, terminal, monkeypatch):  # noqa: F811
    """The synthetic demo with every edge walkable at 1.2 m/s (test fixture only; demo.json is unchanged)."""
    scenario = load_demo()
    network = scenario.inputs.road_network
    edges = tuple(
        item.model_copy(update={"modes": BOTH, "walking_time_s": item.length_m / WALKING_SPEED_M_S})
        for item in network.edges
    )
    inputs = scenario.inputs.model_copy(update={"road_network": network.model_copy(update={"edges": edges})})
    catalog = {"scenario_demo_01": scenario.model_copy(update={"inputs": inputs})}
    monkeypatch.setattr("app.main.load_scenarios", lambda _: catalog)
    with TestClient(create_app(tmp_path / "private", artifacts=tmp_path / "public")) as client:
        incident_id = incident(client)
        completed = submit(client, incident_id, terminal).json()
        assert completed["status"] == "completed", completed
        yield client, incident_id, completed["forecast_id"]


@pytest.fixture
def driving_only(tmp_path, terminal, monkeypatch):  # noqa: F811
    """The synthetic demo as road data prepared before walking existed (every edge driving-only)."""
    scenario = load_demo()
    network = scenario.inputs.road_network
    edges = tuple(item.model_copy(update={"modes": DRIVE, "walking_time_s": None}) for item in network.edges)
    inputs = scenario.inputs.model_copy(update={"road_network": network.model_copy(update={"edges": edges})})
    catalog = {"scenario_demo_01": scenario.model_copy(update={"inputs": inputs})}
    monkeypatch.setattr("app.main.load_scenarios", lambda _: catalog)
    with TestClient(create_app(tmp_path / "private", artifacts=tmp_path / "public")) as client:
        incident_id = incident(client)
        completed = submit(client, incident_id, terminal).json()
        assert completed["status"] == "completed", completed
        yield client, None, None, incident_id, completed["forecast_id"]


def test_walking_route_found_with_risk_and_walking_warning(walkable, check_openapi):
    client, incident_id, forecast_id = walkable
    driving = client.post("/api/routes", json=request_for(incident_id, forecast_id)).json()
    command = request_for(incident_id, forecast_id, travel_mode="walking")
    response = client.post("/api/routes", json=command)
    check_route_response(client, response, check_openapi, request=command)
    body = response.json()
    assert body["status"] == "route_found", body
    assert body["travel_mode"] == "walking" and driving["travel_mode"] == "driving"
    assert body["geometry"] == driving["geometry"] and body["distance_m"] == driving["distance_m"]
    assert body["duration_s"] > 8 * driving["duration_s"]
    assert WALKING_TIMES_WARNING in body["warnings"]
    assert not any(item.startswith("Driving times") for item in body["warnings"])
    assert body["risk"]["level"] in ("safe", "caution", "unsafe") and body["risk"]["reasons"]
    # The destination safety check is location-based and identical; the later walking arrival leaves less clearance.
    assert body["duration_s"] == 1096  # ceil(1315 m / 1.2 m/s)
    assert [item["code"] for item in body["risk"]["reasons"]] == [item["code"] for item in driving["risk"]["reasons"]]
    walking_at_risk, driving_at_risk = body["risk"]["reasons"][1], driving["risk"]["reasons"][1]
    assert walking_at_risk["code"] == "destination_at_risk" and walking_at_risk["at"] == driving_at_risk["at"]
    assert "20 min after arrival" in walking_at_risk["message"] and "36 min" in driving_at_risk["message"]


def test_walking_late_departure_is_blocked_while_driving_is_not(walkable, check_openapi):
    client, incident_id, forecast_id = walkable
    # Find the latest whole-minute departure that still drives through; walking must fail earlier.
    outcomes = {}
    for minute in range(0, 60, 2):
        departure = f"2026-11-27T12:{minute:02d}:00Z"
        outcomes[minute] = tuple(
            client.post("/api/routes", json=request_for(
                incident_id, forecast_id, departure_time=departure, travel_mode=mode,
            )).json()["status"] for mode in ("driving", "walking")
        )
    assert any(statuses == ("route_found", "no_route") for statuses in outcomes.values()), outcomes
    assert not any(statuses == ("no_route", "route_found") for statuses in outcomes.values()), outcomes


def test_walking_on_old_road_data_is_insufficient_data_with_reason_code(driving_only, check_openapi):
    client, _, _, incident_id, forecast_id = driving_only
    command = request_for(incident_id, forecast_id, travel_mode="walking")
    response = client.post("/api/routes", json=command)
    check_route_response(client, response, check_openapi, request=command)
    body = response.json()
    assert body["status"] == "insufficient_data" and body["reason"] == MODE_NOT_SUPPORTED
    assert body["travel_mode"] == "walking" and "geometry" not in body
    assert body["risk"] == {"level": "caution", "reasons": [
        {"code": "mode_not_supported", "severity": "caution", "message": MODE_NOT_SUPPORTED},
    ]}
    assert WALKING_TIMES_WARNING in body["warnings"]


@pytest.mark.parametrize("mode", ["cycling", "Walking", None, 1])
def test_travel_mode_is_validated(live, check_openapi, mode):
    client, _, _, incident_id, forecast_id = live
    response = client.post("/api/routes", json=request_for(incident_id, forecast_id, travel_mode=mode))
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_request"
    body = request_for(incident_id, forecast_id)
    del body["travel_mode"]
    assert client.post("/api/routes", json=body).status_code == 422
    assert RouteRequest.model_validate(request_for(incident_id, forecast_id, travel_mode="walking")).travel_mode == "walking"


def options_body(incident_id, forecast_id, **changes):
    body = request_for(incident_id, forecast_id, **changes)
    del body["travel_mode"]
    return body


def test_options_returns_both_modes_exactly_as_single_requests(walkable, check_openapi):
    client, incident_id, forecast_id = walkable
    command = options_body(incident_id, forecast_id, destination_id=DESTINATION)
    response = client.post("/api/routes/options", json=command)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    check_openapi(client, response, "/api/routes/options", "calculateRouteOptions", request=command)
    body = response.json()
    for mode in ("driving", "walking"):
        single = client.post("/api/routes", json={**command, "travel_mode": mode}).json()
        assert body[mode] == single and single["travel_mode"] == mode


def test_options_on_old_road_data_and_request_errors(driving_only, check_openapi):
    client, _, _, incident_id, forecast_id = driving_only
    body = client.post("/api/routes/options", json=options_body(incident_id, forecast_id)).json()
    assert body["driving"]["status"] == "route_found"
    assert body["walking"]["risk"]["reasons"][0]["code"] == "mode_not_supported"
    for changes, status, code in (
        ({"forecast_id": "missing"}, 404, "forecast_not_found"),
        ({"destination_id": "missing"}, 404, "destination_not_found"),
        ({"travel_mode": "walking"}, 422, "invalid_request"),
    ):
        response = client.post("/api/routes/options", json={**options_body(incident_id, forecast_id), **changes})
        assert response.status_code == status and response.json()["error"]["code"] == code
        assert response.headers["Cache-Control"] == "no-store"
