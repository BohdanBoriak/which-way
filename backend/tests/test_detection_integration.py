import json
from dataclasses import replace
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app import main
from app.engines.contracts import Engines
from app.engines.detection import detect
from app.engines.forecast import forecast
from app.engines.road_clock import plan
from app.forecasts import orchestrator
from app.forecasts.models import StartForecast, make_snapshot
from app.forecasts.repository import ForecastRepository
from app.geodata.models import Point
from app.scenarios import load_demo
from test_forecast_execution import fake_engines
from test_forecast_inputs import incident, synthetic_request


def test_d02_new_snapshot_keeps_only_the_chosen_ignition_and_preserves_shared_sources():
    scenario = load_demo()
    before = scenario.model_dump()
    command = {key: value for key, value in synthetic_request().items() if key != "demo_weather_override"}
    snapshot = make_snapshot(scenario, StartForecast.model_validate(command), "forecast_d02")
    result = detect(snapshot.inputs, snapshot.initial, snapshot.inputs.forecast_reference_time)
    assert result.seed_observation_ids == ("forecast_d02_ignition",)
    assert result.spread_seeds == (Point(type="Point", coordinates=(24.02, 49.03)),)
    assert snapshot.inputs.observations == (snapshot.initial,)
    assert snapshot.inputs.wind.source_id == snapshot.inputs.road_network.source_id == "source_demo_01"
    assert {source.source_id for source in snapshot.inputs.sources} == {"source_demo_01", "forecast_d02_ignition"}
    assert scenario.model_dump() == before


@pytest.mark.parametrize("legacy", [False, True], ids=["new-snapshot", "existing-snapshot"])
def test_d23_real_detection_publishes_only_the_selected_experiment_ignition(tmp_path, monkeypatch, legacy):
    finished = Event()
    trace = []
    original_complete = ForecastRepository.complete

    def complete(self, forecast_id, manifest_url):
        original_complete(self, forecast_id, manifest_url)
        finished.set()

    def run_detection(inputs, initial, reference_time):
        trace.append("detection")
        assert ("observation_demo_01" in {item.observation_id for item in inputs.observations}) == legacy
        result = detect(inputs, initial, reference_time)
        assert result.seed_observation_ids == (initial.observation_id,)
        assert result.initial_hazard == result.spread_seeds == (Point(type="Point", coordinates=(24.02, 49.03)),)
        return result

    def legacy_snapshot(scenario, request, forecast_id):
        snapshot = make_snapshot(scenario, request, forecast_id)
        inputs = snapshot.inputs.model_copy(update={
            "observations": (*scenario.inputs.observations, *snapshot.inputs.observations),
        })
        return snapshot.model_copy(update={"inputs": inputs})

    monkeypatch.setattr(ForecastRepository, "complete", complete)
    if legacy:
        monkeypatch.setattr(orchestrator, "make_snapshot", legacy_snapshot)
    engines = replace(fake_engines(trace), detection=run_detection)
    private, public = tmp_path / "private", tmp_path / "public"
    with TestClient(main.create_app(private, artifacts=public, engines=engines)) as client:
        incident_id = incident(client)
        response = client.post(f"/api/incidents/{incident_id}/forecasts", json=synthetic_request())
        assert response.status_code == 202
        forecast_id = response.json()["forecast_id"]
        assert finished.wait(5)
        result = client.get(f"/api/forecasts/{forecast_id}").json()
        assert result["status"] == "completed"
        assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == forecast_id
        catalog = client.get("/api/scenarios/scenario_demo_01").json()
        assert catalog["initial_observations"][0]["observation_id"] == "observation_demo_01"
    assert trace == ["detection", "forecast", "planner"]

    bundle = public / "forecasts" / forecast_id
    manifest = json.loads((bundle / "manifest.json").read_bytes())
    assert any("fictional input" in limitation for limitation in manifest["limitations"])
    assert {source["source_id"] for source in manifest["sources"]} == {
        "source_demo_01", f"{forecast_id}_ignition", f"{forecast_id}_wind",
    }
    observations = json.loads((bundle / "observations.geojson").read_bytes())["features"]
    assert [feature["properties"]["observation_id"] for feature in observations] == [f"{forecast_id}_ignition"]
    assert observations[0]["geometry"] == {"type": "Point", "coordinates": [24.02, 49.03]}


def test_d24_runtime_registers_real_engines_and_synthetic_demo_completes(tmp_path, monkeypatch):
    finished = Event()
    installed = []
    original_complete = ForecastRepository.complete

    def complete(self, forecast_id, manifest_url):
        original_complete(self, forecast_id, manifest_url)
        finished.set()

    def capture_composition(repository, publisher, engines):
        installed.append(engines)
        return orchestrator.ForecastOrchestrator(repository, publisher, engines)

    monkeypatch.setattr(ForecastRepository, "complete", complete)
    monkeypatch.setattr(main, "ForecastOrchestrator", capture_composition)
    public = tmp_path / "public"
    with TestClient(main.create_app(tmp_path / "private", artifacts=public)) as client:
        assert installed == [Engines(detect, forecast, plan)]
        incident_id = incident(client)
        response = client.post(f"/api/incidents/{incident_id}/forecasts", json=synthetic_request())
        assert response.status_code == 202
        assert finished.wait(5)
        forecast_id = response.json()["forecast_id"]
        state = client.get(f"/api/forecasts/{forecast_id}").json()
        assert state["status"] == "completed"
        assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == forecast_id
    assert (public / "forecasts" / forecast_id / "road_clock.geojson").is_file()
