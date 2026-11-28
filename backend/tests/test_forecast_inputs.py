import json
from copy import deepcopy
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.forecasts.models import StartForecast, make_snapshot
from app.main import create_app
from app.scenarios import ScenarioDefinition, load_demo


def catalog_request() -> dict:
    return {
        "initial_observation": {
            "kind": "catalog_observation", "source_id": "source_demo_01", "observation_id": "observation_demo_01",
        },
        "forecast_reference_time": "2026-11-27T12:00:00Z",
        "forecast_horizon_s": 1800,
        "forecast_step_s": 900,
    }


def synthetic_request() -> dict:
    return {
        **catalog_request(),
        "initial_observation": {
            "kind": "synthetic_ignition", "position": {"type": "Point", "coordinates": [24.02, 49.03]},
            "observed_at": "2026-11-27T11:58:00Z",
        },
        "demo_weather_override": {"demonstration_only": True, "wind_speed_m_s": 8, "wind_from_deg": 145},
    }


@pytest.fixture
def api(tmp_path):
    with TestClient(create_app(tmp_path / "private", artifacts=tmp_path / "public")) as client:
        yield client


def incident(client: TestClient) -> str:
    response = client.post("/api/incidents", json={"scenario_id": "scenario_demo_01"})
    assert response.status_code == 201
    return response.json()["incident_id"]


def test_existing_live_responses_match_openapi(api, check_openapi):
    check_openapi(api, api.get("/api/health"), "/api/health", "getHealth")
    check_openapi(api, api.get("/api/scenarios"), "/api/scenarios", "listScenarios")
    check_openapi(api, api.get("/api/scenarios/scenario_demo_01"), "/api/scenarios/{scenario_id}", "getScenario")
    command = {"scenario_id": "scenario_demo_01"}
    response = api.post("/api/incidents", json=command)
    check_openapi(api, response, "/api/incidents", "createIncident", request=command)


def test_unknown_incident_and_forecast(api, check_openapi):
    start = api.post("/api/incidents/incident_missing/forecasts", json=catalog_request())
    status = api.get("/api/forecasts/forecast_missing")
    assert (start.status_code, start.json()["error"]["code"]) == (404, "incident_not_found")
    assert (status.status_code, status.json()["error"]["code"]) == (404, "forecast_not_found")
    check_openapi(api, start, "/api/incidents/{incident_id}/forecasts", "startForecast")
    check_openapi(api, status, "/api/forecasts/{forecast_id}", "getForecast")


@pytest.mark.parametrize(("changes", "code"), [
    ({"forecast_horizon_s": 0}, "invalid_request"),
    ({"forecast_step_s": -1}, "invalid_request"),
    ({"forecast_step_s": "900"}, "invalid_request"),
    ({"forecast_step_s": 700}, "invalid_request"),
    ({"forecast_step_s": 1}, "invalid_request"),
    ({"forecast_horizon_s": 90000}, "invalid_request"),
    ({"forecast_reference_time": "2026-11-27 12:00:00Z"}, "invalid_request"),
    ({"forecast_reference_time": "2026-11-27T12:00:00+00:00"}, "invalid_request"),
    ({"forecast_reference_time": "2026-11-27T12:01:00Z"}, "invalid_forecast_inputs"),
    ({"demo_weather_override": None}, "invalid_request"),
    ({"demo_weather_override": {"demonstration_only": 1, "wind_speed_m_s": 3, "wind_from_deg": 0}}, "invalid_request"),
    ({"demo_weather_override": {"demonstration_only": True, "wind_speed_m_s": 3, "wind_from_deg": 360}}, "invalid_request"),
    ({"request_origin": [24, 49]}, "invalid_request"),
    ({"initial_observation": {**catalog_request()["initial_observation"], "source_id": "unrelated"}}, "invalid_forecast_inputs"),
    ({"initial_observation": {**catalog_request()["initial_observation"], "observation_id": "unrelated"}}, "invalid_forecast_inputs"),
    ({"initial_observation": {
        **synthetic_request()["initial_observation"], "observed_at": "2026-11-27T12:10:00Z",
    }}, "invalid_forecast_inputs"),
    ({"initial_observation": {
        **synthetic_request()["initial_observation"], "position": {"type": "Point", "coordinates": [25, 49]},
    }}, "invalid_forecast_inputs"),
    ({"initial_observation": {
        **synthetic_request()["initial_observation"], "position": {"type": "Point", "coordinates": [24, 100]},
    }}, "invalid_request"),
])
def test_start_rejects_invalid_requests(api, changes, code):
    response = api.post(f"/api/incidents/{incident(api)}/forecasts", json={**catalog_request(), **changes})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_start_rejects_nonfinite_wind(api, token):
    request = json.dumps(synthetic_request()).replace('"wind_speed_m_s": 8', f'"wind_speed_m_s": {token}')
    response = api.post(
        f"/api/incidents/{incident(api)}/forecasts", content=request, headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_forecast_validation_error_matches_openapi(api, check_openapi):
    response = api.post(f"/api/incidents/{incident(api)}/forecasts", json={**catalog_request(), "forecast_step_s": 0})
    assert response.status_code == 422
    check_openapi(api, response, "/api/incidents/{incident_id}/forecasts", "startForecast")


def test_synthetic_overrides_are_snapshot_local():
    scenario = load_demo()
    baseline = scenario.model_dump()
    snapshot = make_snapshot(scenario, StartForecast.model_validate(synthetic_request()), "forecast_synthetic")
    assert snapshot.initial.observation_type == "synthetic_ignition"
    assert snapshot.initial.geometry.coordinates == (24.02, 49.03)
    assert snapshot.initial.source_id != scenario.inputs.observations[0].source_id
    assert snapshot.inputs.wind.source_id == "forecast_synthetic_wind"
    assert (snapshot.inputs.wind.wind_speed_m_s, snapshot.inputs.wind.wind_from_deg) == (8, 145)
    snapshot.inputs.observations[0].geometry.coordinates = (24.01, 49.01)
    snapshot.destinations[0].position.coordinates = (24.01, 49.01)
    assert scenario.model_dump() == baseline
    unmodified = make_snapshot(scenario, StartForecast.model_validate(catalog_request()), "forecast_catalog")
    assert unmodified.inputs.model_dump() == baseline["inputs"]


@pytest.fixture
def historical_payload():
    data = load_demo().model_dump()
    inputs = data["inputs"]
    inputs["scenario_type"] = "historical"
    inputs["sources"][0].update(provenance="observed", availability_evidence="Test-only availability record")
    inputs["observations"][0].update(provenance="observed", observation_type="active_fire")
    inputs["wind"]["valid_at"] = datetime(2026, 11, 27, 11, 48, tzinfo=UTC)
    return data


def test_historical_cutoff_revalidates_source_availability(historical_payload):
    request = StartForecast.model_validate({
        **catalog_request(), "forecast_reference_time": "2026-11-27T11:48:00Z",
    })
    scenario = ScenarioDefinition.model_validate(historical_payload)
    with pytest.raises(ValueError, match="not verified at the cutoff"):
        make_snapshot(scenario, request, "forecast_early")

    received_late = deepcopy(historical_payload)
    received_late["inputs"]["sources"][0]["available_at"] = datetime(2026, 11, 27, 11, 47, tzinfo=UTC)
    scenario = ScenarioDefinition.model_validate(received_late)
    with pytest.raises(ValueError, match="Observation availability"):
        make_snapshot(scenario, request, "forecast_early")

    received_late["inputs"]["observations"][0]["received_at"] = request.forecast_reference_time
    scenario = ScenarioDefinition.model_validate(received_late)
    assert make_snapshot(scenario, request, "forecast_at_cutoff").initial.received_at == request.forecast_reference_time

    received_late["inputs"]["sources"][0]["availability_evidence"] = None
    with pytest.raises(ValueError, match="not verified at the cutoff"):
        ScenarioDefinition.model_validate(received_late)


@pytest.mark.parametrize("kind", ["ignition", "override"])
def test_historical_scenario_rejects_synthetic_inputs(historical_payload, kind):
    scenario = ScenarioDefinition.model_validate(historical_payload)
    request = catalog_request()
    if kind == "ignition":
        request["initial_observation"] = synthetic_request()["initial_observation"]
    else:
        request["demo_weather_override"] = synthetic_request()["demo_weather_override"]
    with pytest.raises(ValueError, match="require a synthetic scenario"):
        make_snapshot(scenario, StartForecast.model_validate(request), "forecast_historical")
