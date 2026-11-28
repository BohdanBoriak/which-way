from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(create_app(tmp_path)) as test_client:
        yield test_client


def test_list_scenarios(client: TestClient) -> None:
    response = client.get("/api/scenarios")
    assert response.status_code == 200
    listed = {item["scenario_id"]: item for item in response.json()}
    assert set(listed) == {"scenario_demo_01", "scenario_emsr435"}
    scenario = listed["scenario_demo_01"]
    assert set(scenario) == {
        "scenario_id", "name", "description", "hazard_type", "scenario_type",
        "bounds", "reference_time", "data_sources",
    }
    assert scenario["scenario_id"] == "scenario_demo_01"
    assert scenario["scenario_type"] == "synthetic"
    assert scenario["hazard_type"] == "wildfire"
    source, = scenario["data_sources"]
    assert set(source) == {"source_id", "name", "provenance", "dataset_reference"}
    assert source["provenance"] == "synthetic"


def test_get_scenario(client: TestClient) -> None:
    response = client.get("/api/scenarios/scenario_demo_01")
    assert response.status_code == 200
    scenario = response.json()
    observation, = scenario["initial_observations"]
    assert observation["source_id"] == scenario["data_sources"][0]["source_id"]
    assert observation["observed_at"] <= observation["received_at"] <= scenario["reference_time"]
    assert scenario["demonstration_start_positions"][0]["position"]["type"] == "Point"
    assert scenario["evacuation_points"][0]["verification_status"] == "demonstration"


def test_incident_create_and_get(client: TestClient) -> None:
    before = datetime.now(UTC)
    response = client.post("/api/incidents", json={"scenario_id": "scenario_demo_01"})
    assert response.status_code == 201
    incident = response.json()
    assert set(incident) == {"incident_id", "scenario_id", "status", "forecast_id", "created_at"}
    assert incident["status"] == "created"
    assert incident["forecast_id"] is None
    assert incident["scenario_id"] == "scenario_demo_01"
    assert incident["created_at"].endswith("Z")
    assert before <= datetime.fromisoformat(incident["created_at"]) <= datetime.now(UTC)
    returned = client.get(f"/api/incidents/{incident['incident_id']}")
    assert returned.status_code == 200
    assert returned.json() == incident
    next_incident = client.post("/api/incidents", json={"scenario_id": "scenario_demo_01"})
    assert next_incident.json()["incident_id"] != incident["incident_id"]


def test_incident_survives_restart(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path)) as first:
        response = first.post("/api/incidents", json={"scenario_id": "scenario_demo_01"})
        assert response.status_code == 201
        incident = response.json()
    with TestClient(create_app(tmp_path)) as restarted:
        response = restarted.get(f"/api/incidents/{incident['incident_id']}")
        assert response.status_code == 200
        assert response.json() == incident


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("/api/scenarios/absent", "scenario_not_found"),
        ("/api/scenarios/emsr435", "scenario_not_found"),
        ("/api/incidents/absent", "incident_not_found"),
    ],
)
def test_missing_resources(client: TestClient, path: str, code: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert set(response.json()) == {"error"}
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["message"]


def test_incident_for_missing_scenario(client: TestClient) -> None:
    response = client.post("/api/incidents", json={"scenario_id": "absent"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "scenario_not_found"


@pytest.mark.parametrize(
    "body",
    [{}, [], {"scenario_id": 1}, {"scenario_id": ""}, {"scenario_id": "../x"},
     {"scenario_id": "scenario_demo_01", "forecast_id": "undeclared"}],
)
def test_invalid_incident_requests(client: TestClient, body: object) -> None:
    response = client.post("/api/incidents", json=body)
    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_request", "message": "Check the request fields and types."}}


def test_malformed_json_and_path(client: TestClient) -> None:
    malformed = client.post("/api/incidents", content="{", headers={"Content-Type": "application/json"})
    path = client.get("/api/scenarios/invalid%20id")
    assert malformed.status_code == path.status_code == 422
    assert malformed.json() == path.json()
