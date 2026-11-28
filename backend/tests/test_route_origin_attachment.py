"""Honest attachment of an off-graph route origin to the nearest drivable road node."""

from dataclasses import replace
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app.config import route_attach_m
from app.engines.contracts import RoadClockEdge
from app.engines.origin import attach_origin
from app.geodata.models import RoadEdge, RoadNetwork, RoadNode
from app.main import create_app
from app.routes import RouteRequest, evaluate_route
from test_forecast_inputs import incident
from test_road_clock_integration import submit, terminal  # noqa: F401
from test_routes_api import ORIGIN, check_route_response, live, request_for  # noqa: F401

NEAR = [24.0064, 49.0101]


def point(coordinates):
    return {"type": "Point", "coordinates": coordinates}


def test_exact_node_keeps_the_unattached_result(live):
    client, _, _, incident_id, forecast_id = live
    body = client.post("/api/routes", json=request_for(incident_id, forecast_id)).json()
    assert body["status"] == "route_found" and "origin_attachment_m" not in body
    assert body["geometry"]["coordinates"][0] == ORIGIN


def test_near_point_attaches_and_reports_the_access_leg(live, check_openapi):
    client, _, _, incident_id, forecast_id = live
    exact = client.post("/api/routes", json=request_for(incident_id, forecast_id)).json()
    command = request_for(incident_id, forecast_id, origin=point(NEAR))
    response = client.post("/api/routes", json=command)
    check_route_response(client, response, check_openapi, request=command)
    body = response.json()
    assert body["status"] == "route_found", body
    assert 25 < body["origin_attachment_m"] < 40
    # The geometry, distance and duration cover only the graph path from the attached node.
    assert body["geometry"] == exact["geometry"]
    assert body["distance_m"] == exact["distance_m"] and body["duration_s"] == exact["duration_s"]
    warning = f"Start attached to the nearest road node {round(body['origin_attachment_m'])} m away; " \
        "the access leg to it is not evaluated against the hazard."
    assert warning in body["warnings"] and body["warnings"][:-1] == exact["warnings"]
    assert client.post("/api/routes", json=command).json() == body


def test_attached_unavailable_result_keeps_the_attachment(live, check_openapi):
    client, _, _, incident_id, forecast_id = live
    command = request_for(incident_id, forecast_id, origin=point(NEAR), departure_time="2026-11-27T12:40:00Z")
    response = client.post("/api/routes", json=command)
    check_route_response(client, response, check_openapi, request=command)
    body = response.json()
    assert body["status"] == "no_route" and body["origin_attachment_m"] > 0
    assert any(item.startswith("Start attached") for item in body["warnings"])


def test_far_point_is_outside_the_road_network(live, check_openapi):
    client, _, _, incident_id, forecast_id = live
    command = request_for(incident_id, forecast_id, origin=point([24.03, 49.03]))
    response = client.post("/api/routes", json=command)
    check_route_response(client, response, check_openapi, request=command)
    body = response.json()
    assert body["status"] == "insufficient_data" and "origin_outside_road_network" in body["reason"]
    assert "1500 m" in body["reason"] and "origin_attachment_m" not in body


def test_point_near_the_destination_attaches_to_a_node_with_outgoing_access(live):
    client, _, _, incident_id, forecast_id = live
    body = client.post("/api/routes", json=request_for(incident_id, forecast_id, origin=point([24.0208, 49.0159]))).json()
    # demo_node_3 is the destination and has no outgoing edge, so the start attaches to demo_node_2.
    assert body["status"] == "route_found", body
    assert body["geometry"]["coordinates"][0] == [24.012, 49.011]
    assert body["origin_attachment_m"] > 600


def test_zero_disables_attachment(live, monkeypatch, tmp_path, terminal):  # noqa: F811
    _, repository, _, incident_id, forecast_id = live
    clock = repository.load_road_clock(forecast_id)
    command = RouteRequest.model_validate(request_for(incident_id, forecast_id, origin=point(NEAR)))
    disabled = evaluate_route(command, clock, 60, 0)
    assert disabled.status == "insufficient_data" and disabled.origin_attachment_m is None
    assert disabled.reason == "The origin does not identify a unique node in the pinned driving graph."
    assert evaluate_route(command, clock, 60, 10).status == "insufficient_data"
    assert evaluate_route(command, clock, 60, 40).status == "route_found"

    monkeypatch.setenv("WHICH_WAY_ROUTE_ATTACH_M", "0")
    with TestClient(create_app(tmp_path / "private", artifacts=tmp_path / "public")) as client:
        incident_id = incident(client)
        forecast_id = submit(client, incident_id, terminal).json()["forecast_id"]
        body = client.post("/api/routes", json=request_for(incident_id, forecast_id, origin=point(NEAR))).json()
        assert body["status"] == "insufficient_data" and "origin_attachment_m" not in body


def test_prefers_a_node_whose_access_is_not_affected_at_departure(live):
    _, repository, _, incident_id, forecast_id = live
    clock = repository.load_road_clock(forecast_id)
    edges = tuple(
        RoadClockEdge(edge.edge_id, "already_affected", None, None) if edge.edge_id == "demo_edge_1_2" else edge
        for edge in clock.edges
    )
    attached = attach_origin(clock.graph, edges, clock.snapshot.inputs.metric_crs, tuple(NEAR), Fraction(0), 1500)
    assert attached is not None and attached.node_id == "demo_node_2"
    # Without an unaffected alternative the nearest drivable node is still used; Road Clock decides the route.
    alone = attach_origin(clock.graph, edges, clock.snapshot.inputs.metric_crs, tuple(NEAR), Fraction(0), 100)
    assert alone is not None and alone.node_id == "demo_node_1"
    command = RouteRequest.model_validate(request_for(incident_id, forecast_id, origin=point(NEAR)))
    assert evaluate_route(command, replace(clock, edges=edges), 60, 100).status == "no_route"

    burned = tuple(replace(edge, burned_area_restricted=True) if edge.edge_id == "demo_edge_1_2" else edge for edge in clock.edges)
    attached = attach_origin(clock.graph, burned, clock.snapshot.inputs.metric_crs, tuple(NEAR), Fraction(0), 1500)
    assert attached is not None and attached.node_id == "demo_node_2"
    # A start inside the burned area still attaches, so the outcome names the hazard, not the road coverage.
    result = evaluate_route(command, replace(clock, edges=burned), 60, 100)
    assert result.status == "no_route" and result.origin_attachment_m is not None


def _symmetric_graph(order):
    nodes = {
        "node_b": RoadNode(node_id="node_b", position=(26.99, 50.0)),
        "node_a": RoadNode(node_id="node_a", position=(27.01, 50.0)),
        "node_c": RoadNode(node_id="node_c", position=(27.0, 50.05)),
    }
    edges = [
        RoadEdge(edge_id=f"edge_{name}", from_node_id=f"node_{name}", to_node_id="node_c",
                 coordinates=(nodes[f"node_{name}"].position, nodes["node_c"].position),
                 length_m=1000, speed_m_s=10, travel_time_s=100, speed_basis="synthetic")
        for name in order
    ]
    return RoadNetwork(source_id="source_test", nodes=tuple(nodes[f"node_{name}"] for name in (*order, "c")), edges=edges)


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")])
def test_equidistant_candidates_break_ties_on_node_id(order):
    graph = _symmetric_graph(order)
    exposures = tuple(RoadClockEdge(edge.edge_id, "not_affected_within_horizon", None, None) for edge in graph.edges)
    # EPSG:32635 has its central meridian at 27 E, so both candidates are mirror images.
    attached = attach_origin(graph, exposures, "EPSG:32635", (27.0, 50.0), Fraction(0), 1500)
    assert attached is not None and attached.node_id == "node_a"
    assert attach_origin(graph, exposures, "EPSG:32635", (27.0, 50.0), Fraction(0), 500) is None


@pytest.mark.parametrize(("value", "expected"), [(None, 1500), ("0", 0), ("5000", 5000), ("250.5", 250.5)])
def test_attachment_setting(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("WHICH_WAY_ROUTE_ATTACH_M", raising=False)
    else:
        monkeypatch.setenv("WHICH_WAY_ROUTE_ATTACH_M", value)
    assert route_attach_m() == expected


@pytest.mark.parametrize("value", ["-1", "5000.1", "nan", "inf", "far"])
def test_attachment_setting_rejects_invalid_values(monkeypatch, value):
    monkeypatch.setenv("WHICH_WAY_ROUTE_ATTACH_M", value)
    with pytest.raises(ValueError):
        route_attach_m()
