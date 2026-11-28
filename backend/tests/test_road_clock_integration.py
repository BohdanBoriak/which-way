import json
import sqlite3
from contextlib import closing
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app.engines.contracts import Engines
from app.forecasts.publisher import ForecastPublisher
from app.forecasts.repository import ForecastRepository, InvalidTransition
from app.main import create_app
from app.scenarios import load_demo
from test_forecast_inputs import catalog_request, incident, synthetic_request


@pytest.fixture
def terminal(monkeypatch):
    finished = Event()

    def watch(method):
        def signal(self, *args):
            method(self, *args)
            finished.set()
        return signal

    monkeypatch.setattr(ForecastRepository, "complete", watch(ForecastRepository.complete))
    monkeypatch.setattr(ForecastRepository, "fail", watch(ForecastRepository.fail))
    return finished


def submit(client, incident_id, terminal, command=None):
    terminal.clear()
    response = client.post(
        f"/api/incidents/{incident_id}/forecasts", json=command or {**catalog_request(), "forecast_horizon_s": 3600},
    )
    assert response.status_code == 202
    assert terminal.wait(8)
    return client.get(f"/api/forecasts/{response.json()['forecast_id']}")


def test_rc22_all_real_engines_publish_road_clock_and_activate_incident(tmp_path, terminal, check_openapi):
    public = tmp_path / "public"
    with TestClient(create_app(tmp_path / "private", artifacts=public)) as client:
        incident_id = incident(client)
        response = submit(client, incident_id, terminal)
        result = response.json()
        assert result["status"] == "completed", result
        check_openapi(client, response, "/api/forecasts/{forecast_id}", "getForecast")
        forecast_id = result["forecast_id"]
        assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == forecast_id

    directory = public / "forecasts" / forecast_id
    manifest = json.loads((directory / "manifest.json").read_bytes())
    assert manifest["schema_version"] == "1.0"
    assert result["manifest_url"] == f"/data/forecasts/{forecast_id}/manifest.json"
    assert {layer["role"] for layer in manifest["layers"]} >= {"observations", "hazard_forecast", "road_clock"}
    clock = json.loads((directory / "road_clock.geojson").read_bytes())
    graph = load_demo().inputs.road_network
    assert len(clock["features"]) == len(graph.edges)
    for feature, edge in zip(clock["features"], graph.edges, strict=True):
        props = feature["properties"]
        assert props["edge_id"] == edge.edge_id
        assert feature["geometry"]["coordinates"] == [list(coordinates) for coordinates in edge.coordinates]
        assert set(props) == {
            "forecast_id", "edge_id", "hazard_arrival_time", "seconds_to_hazard", "availability_status", "provenance",
        }
    assert any(item["properties"]["availability_status"] == "predicted_affected" for item in clock["features"])


def test_rc23_private_record_precedes_publication_and_reloads_after_restart(tmp_path, monkeypatch, terminal):
    storage, public = tmp_path / "private", tmp_path / "public"
    repository = ForecastRepository(storage / "incidents.sqlite3")
    original_publish = ForecastPublisher.publish
    observed = []

    def inspect_publish(self, forecast_id, staged):
        with closing(sqlite3.connect(repository.database)) as connection:
            row = connection.execute(
                "SELECT result_json FROM forecast_road_clock WHERE forecast_id = ?", (forecast_id,),
            ).fetchone()
        assert row is not None
        assert repository.load_road_clock(forecast_id) is None
        observed.append(json.loads(row[0]))
        original_publish(self, forecast_id, staged)

    monkeypatch.setattr(ForecastPublisher, "publish", inspect_publish)
    with TestClient(create_app(storage, artifacts=public)) as client:
        incident_id = incident(client)
        result = submit(client, incident_id, terminal).json()
        assert result["status"] == "completed", result
        forecast_id = result["forecast_id"]
        before = repository.load_road_clock(forecast_id)
    assert len(observed) == 1
    assert before.graph == load_demo().inputs.road_network
    assert before.metadata.exposure_buffer_m == 30
    assert before.metadata.initialization.kind == "synthetic_demonstration"
    assert not before.metadata.initialization.eligible_for_operational_decisions
    assert any(edge.lower_bound_s % 1 for edge in before.edges if edge.lower_bound_s is not None)
    with pytest.raises(InvalidTransition):
        repository.record_road_clock(forecast_id, "{}")

    monkeypatch.setattr("app.main.load_scenarios", lambda _: {})
    with TestClient(create_app(storage, artifacts=public, engines=Engines())) as restarted:
        assert restarted.get(f"/api/forecasts/{forecast_id}").json()["status"] == "completed"
        assert restarted.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == forecast_id
        assert ForecastRepository(repository.database).load_road_clock(forecast_id) == before


def test_rc24_failed_replacement_preserves_active_road_clock(tmp_path, terminal):
    storage, public = tmp_path / "private", tmp_path / "public"
    database = ForecastRepository(storage / "incidents.sqlite3")
    with TestClient(create_app(storage, artifacts=public)) as client:
        incident_id = incident(client)
        current = submit(client, incident_id, terminal).json()
        assert current["status"] == "completed", current
        command = synthetic_request()
        command["demo_weather_override"]["wind_speed_m_s"] = 1_000_000
        failed = submit(client, incident_id, terminal, command).json()
        assert failed["status"] == "failed" and failed["error"]["code"] == "invalid_spread_parameters"
        assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == current["forecast_id"]
        assert database.load_road_clock(failed["forecast_id"]) is None
        assert database.load_road_clock(current["forecast_id"]) is not None
        assert not (public / "forecasts" / failed["forecast_id"]).exists()
