import sqlite3
from contextlib import closing
from dataclasses import replace
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from app.engines.contracts import Engines
from app.forecasts.models import StartForecast, make_snapshot
from app.forecasts.repository import ForecastRepository
from app.main import create_app
from app.routes import RouteRequest, _conservative_float, evaluate_route
from app.scenarios import load_demo
from test_forecast_inputs import catalog_request, incident
from test_road_clock_integration import submit, terminal


ORIGIN = [24.006, 49.01]
DESTINATION = "destination_demo_01"


def request_for(incident_id, forecast_id, **changes):
    return {
        "incident_id": incident_id, "forecast_id": forecast_id,
        "origin": {"type": "Point", "coordinates": ORIGIN},
        "departure_time": "2026-11-27T12:00:00Z", "travel_mode": "driving",
        **changes,
    }


@pytest.fixture
def live(tmp_path, terminal):
    storage, public = tmp_path / "private", tmp_path / "public"
    with TestClient(create_app(storage, artifacts=public)) as client:
        incident_id = incident(client)
        completed = submit(client, incident_id, terminal).json()
        assert completed["status"] == "completed", completed
        yield client, ForecastRepository(storage / "incidents.sqlite3"), public, incident_id, completed["forecast_id"]


def check_route_response(client, response, check_openapi, *, request=None):
    assert response.headers["Cache-Control"] == "no-store"
    check_openapi(client, response, "/api/routes", "calculateRoute", request=request)


def test_live_demo_route_uses_sealed_fractional_bounds_and_reconstructs_geometry(live, check_openapi):
    client, repository, _, incident_id, forecast_id = live
    request = request_for(incident_id, forecast_id, destination_id=DESTINATION)
    response = client.post("/api/routes", json=request)
    assert response.status_code == 200
    check_route_response(client, response, check_openapi, request=request)
    body = response.json()
    assert body["status"] == "route_found", body
    assert body["forecast_id"] == forecast_id
    assert body["duration_s"] == 132 and body["estimated_arrival_time"] == "2026-11-27T12:02:12Z"
    assert body["distance_m"] == 1315
    assert body["geometry"] == {"type": "LineString", "coordinates": [ORIGIN, [24.012, 49.011], [24.021, 49.016]]}
    clock = repository.load_road_clock(forecast_id)
    assert body["destination"] == clock.snapshot.destinations[0].model_dump(mode="json")
    exposure = next(edge for edge in clock.edges if edge.edge_id == "demo_edge_2_3")
    assert body["minimum_time_margin_s"] == pytest.approx(exposure.lower_bound_s - 131.5)
    assert body["minimum_time_margin_s"] > exposure.seconds_to_hazard - 131.5
    assert any("60 s" in item for item in body["warnings"])
    assert any("synthetic" in item for item in body["warnings"])
    assert "origin_attachment_m" not in body and not any("attached" in item for item in body["warnings"])
    # The requested demo destination is reached by the modeled fire 36 min after arrival: a last-resort place.
    assert any("at 12:38 UTC, only 36 min after the estimated arrival" in item for item in body["warnings"])
    assert body["risk"] == {"level": "unsafe", "reasons": [{
        "code": "destination_at_risk", "severity": "unsafe", "at": "2026-11-27T12:38:21Z",
        "message": "The fire may reach the destination 36 min after arrival; do not stay there.",
    }]}
    assert client.post("/api/routes", json=request).json() == body


def test_preserves_submicrosecond_departure_and_never_rounds_the_margin_up(live):
    client, repository, _, incident_id, forecast_id = live
    command = request_for(incident_id, forecast_id, departure_time="2026-11-27T12:00:00.000000125Z")
    result = client.post("/api/routes", json=command).json()
    assert result["status"] == "route_found"
    assert result["estimated_arrival_time"] == "2026-11-27T12:02:12.000000125Z"
    exposure = next(edge for edge in repository.load_road_clock(forecast_id).edges if edge.edge_id == "demo_edge_2_3")
    exact_gap = Fraction(exposure.lower_bound_s) - Fraction("131.500000125")
    assert Fraction(result["minimum_time_margin_s"]) <= exact_gap
    assert float(exact_gap) == pytest.approx(result["minimum_time_margin_s"])


def test_margin_json_decimal_is_conservative_even_for_a_representable_binary_value():
    gap = Fraction(0.3)
    assert Fraction("0.3") > gap
    assert Fraction(str(_conservative_float(gap))) <= gap


@pytest.mark.parametrize(("changes", "status", "code", "level"), [
    ({"origin": {"type": "Point", "coordinates": [24.2, 49.2]}}, "insufficient_data", "origin_outside_road_network", "caution"),
    ({"origin": {"type": "Point", "coordinates": [24.021, 49.016]}}, "insufficient_data", "insufficient_data", "caution"),
    ({"departure_time": "2026-11-27T11:59:59.9999999Z"}, "insufficient_data", "outside_forecast", "caution"),
    ({"departure_time": "2026-11-27T13:00:00.0000001Z"}, "insufficient_data", "outside_forecast", "caution"),
    ({"departure_time": "2026-11-27T12:40:00Z"}, "no_route", "no_route", "unsafe"),
])
def test_unavailable_has_no_route_geometry(live, check_openapi, changes, status, code, level):
    client, _, _, incident_id, forecast_id = live
    command = request_for(incident_id, forecast_id, **changes)
    response = client.post("/api/routes", json=command)
    body = response.json()
    assert response.status_code == 200 and body["status"] == status
    assert set(body) == {"forecast_id", "travel_mode", "status", "reason", "warnings", "risk"}
    assert body["risk"] == {"level": level, "reasons": [{"code": code, "severity": level, "message": body["reason"]}]}
    check_route_response(client, response, check_openapi, request=command)


@pytest.mark.parametrize(("changes", "code", "error"), [
    ({"incident_id": "missing"}, 404, "incident_not_found"),
    ({"forecast_id": "missing"}, 404, "forecast_not_found"),
    ({"destination_id": "missing"}, 404, "destination_not_found"),
    ({"destination_id": None}, 422, "invalid_request"),
    ({"travel_mode": "cycling"}, 422, "invalid_request"),
    ({"departure_time": "2026-11-27T12:00:00+00:00"}, 422, "invalid_request"),
    ({"origin": {"type": "Point", "coordinates": ["24.006", 49.01]}}, 422, "invalid_request"),
    ({"origin": {"type": "Point", "coordinates": [True, 49.01]}}, 422, "invalid_request"),
    ({"origin": {"type": "Point", "coordinates": [24.006, 91]}}, 422, "invalid_request"),
    ({"unknown_property": 4}, 422, "invalid_request"),
])
def test_canonical_route_errors(live, check_openapi, changes, code, error):
    client, _, _, incident_id, forecast_id = live
    command = {**request_for(incident_id, forecast_id), **changes}
    response = client.post("/api/routes", json=command)
    assert response.status_code == code and response.json()["error"]["code"] == error
    check_route_response(client, response, check_openapi, request=command if code != 422 else None)


def test_other_incident_and_incomplete_forecast_conflicts(live, check_openapi, monkeypatch):
    client, repository, _, incident_id, forecast_id = live
    different = incident(client)
    response = client.post("/api/routes", json=request_for(different, forecast_id))
    assert response.status_code == 409 and response.json()["error"]["code"] == "forecast_incident_mismatch"
    check_route_response(client, response, check_openapi)

    monkeypatch.setattr(ForecastRepository, "claim", lambda _: None)
    request = StartForecast.model_validate(catalog_request())
    repository.enqueue("pending_route", incident_id, request, make_snapshot(load_demo(), request, "pending_route"))
    response = client.post("/api/routes", json=request_for(incident_id, "pending_route"))
    assert response.status_code == 409 and response.json()["error"]["code"] == "forecast_not_completed"
    check_route_response(client, response, check_openapi)


@pytest.mark.parametrize("damage", ["missing", "corrupt", "unsealed", "public"])
def test_route_refuses_missing_or_corrupted_private_and_public_evidence(live, damage):
    client, repository, public, incident_id, forecast_id = live
    with closing(sqlite3.connect(repository.database)) as connection, connection:
        if damage == "missing":
            connection.execute("DELETE FROM forecast_road_clock WHERE forecast_id = ?", (forecast_id,))
        elif damage == "corrupt":
            connection.execute("UPDATE forecast_road_clock SET result_json = '{}' WHERE forecast_id = ?", (forecast_id,))
        elif damage == "unsealed":
            connection.execute("UPDATE forecasts SET road_clock_sha256 = NULL WHERE forecast_id = ?", (forecast_id,))
        else:
            (public / "forecasts" / forecast_id / "manifest.json").write_text("{}", encoding="utf-8")
    response = client.post("/api/routes", json=request_for(incident_id, forecast_id))
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["status"] == "insufficient_data" and "geometry" not in response.json()


def test_pinned_forecast_uses_its_destinations_after_replacement_and_restart(tmp_path, terminal, monkeypatch):
    storage, public = tmp_path / "private", tmp_path / "public"
    scenario = load_demo()
    catalog = {"scenario_demo_01": scenario}
    monkeypatch.setattr("app.main.load_scenarios", lambda _: catalog)
    destination = scenario.evacuation_points[0]
    nearer = destination.model_copy(update={
        "position": destination.position.model_copy(update={"coordinates": (24.012, 49.011)}),
        "destination_id": "destination_near", "name": "Nearer synthetic meeting point",
    })
    with TestClient(create_app(storage, artifacts=public)) as client:
        incident_id = incident(client)
        first = submit(client, incident_id, terminal).json()["forecast_id"]
        original = client.post("/api/routes", json=request_for(incident_id, first)).json()
        assert original["status"] == "route_found" and original["destination"]["destination_id"] == DESTINATION
        catalog["scenario_demo_01"] = scenario.model_copy(update={"evacuation_points": (destination, nearer)})
        second = submit(client, incident_id, terminal).json()["forecast_id"]
        assert first != second and client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == second

    catalog.clear()
    with TestClient(create_app(storage, artifacts=public, engines=Engines())) as client:
        pinned = client.post("/api/routes", json=request_for(incident_id, first)).json()
        assert pinned == original
        replacement = client.post("/api/routes", json=request_for(incident_id, second)).json()
        assert replacement["status"] == "route_found" and replacement["destination"]["destination_id"] == "destination_near"
        assert replacement["duration_s"] == 46 and "minimum_time_margin_s" not in replacement
        selected = client.post("/api/routes", json=request_for(incident_id, second, destination_id=DESTINATION)).json()
        assert selected["status"] == "route_found" and selected["destination"]["destination_id"] == DESTINATION
        assert client.post("/api/routes", json=request_for(incident_id, first, destination_id="destination_near")).status_code == 404


def test_unverified_or_unattached_destination_and_ambiguous_origin(live):
    _, repository, _, incident_id, forecast_id = live
    clock = repository.load_road_clock(forecast_id)
    command = RouteRequest.model_validate(request_for(incident_id, forecast_id))
    original = clock.snapshot.destinations[0]
    unverified = original.model_copy(update={"verification_status": "unverified", "provenance": "observed"})
    unbound = original.model_copy(update={
        "position": original.position.model_copy(update={"coordinates": (24.02101, 49.016)}),
    })
    for destination in (unverified, unbound):
        snapshot = clock.snapshot.model_copy(update={"destinations": (destination,)})
        result = evaluate_route(command, replace(clock, snapshot=snapshot), 60)
        assert result.status == "insufficient_data"

    snapshot = clock.snapshot.model_copy(update={"destinations": (original, unbound)})
    assert evaluate_route(command, replace(clock, snapshot=snapshot), 60).status == "insufficient_data"

    observed = clock.snapshot.inputs.model_copy(update={"scenario_type": "current"})
    snapshot = clock.snapshot.model_copy(update={"inputs": observed})
    assert evaluate_route(command, replace(clock, snapshot=snapshot), 60).status == "insufficient_data"
    official = unverified.model_copy(update={"verification_status": "officially_verified"})
    snapshot = snapshot.model_copy(update={"destinations": (official,)})
    assert evaluate_route(command, replace(clock, snapshot=snapshot), 60).status == "route_found"

    duplicate = clock.graph.nodes[0].model_copy(update={"node_id": "another_at_origin"})
    ambiguous = clock.graph.model_copy(update={"nodes": (*clock.graph.nodes, duplicate)})
    snapshot = clock.snapshot.model_copy(update={"inputs": clock.snapshot.inputs.model_copy(update={"road_network": ambiguous})})
    assert evaluate_route(command, replace(clock, snapshot=snapshot), 60).status == "insufficient_data"


def test_configured_margin_changes_eligibility(tmp_path, terminal, monkeypatch):
    monkeypatch.setenv("WHICH_WAY_ROUTING_MARGIN_S", "2200")
    with TestClient(create_app(tmp_path / "private", artifacts=tmp_path / "public")) as client:
        incident_id = incident(client)
        completed = submit(client, incident_id, terminal).json()
        assert completed["status"] == "completed"
        route = client.post("/api/routes", json=request_for(incident_id, completed["forecast_id"])).json()
        assert route["status"] == "no_route"
        assert any("2200 s" in item for item in route["warnings"])
