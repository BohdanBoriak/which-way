import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.scenarios import load_demo
from test_forecast_inputs import incident
from test_road_clock_integration import submit, terminal  # noqa: F401  (fixture)


DEMO = load_demo()
COPY = DEMO.model_copy(update={"inputs": DEMO.inputs.model_copy(update={"scenario_id": "scenario_copy_01"})})


def historical(scenario):
    return scenario.model_copy(update={"inputs": scenario.inputs.model_copy(update={"scenario_type": "historical"})})


@pytest.fixture
def env(tmp_path, monkeypatch, terminal):
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "0")
    monkeypatch.delenv("WHICH_WAY_DEMO_INCIDENT_ID", raising=False)
    catalog = {"scenario_demo_01": DEMO, "scenario_copy_01": COPY}
    monkeypatch.setattr("app.main.load_scenarios", lambda _: catalog)
    storage, public = tmp_path / "private", tmp_path / "public"

    def client(pinned=None):
        if pinned is None:
            monkeypatch.delenv("WHICH_WAY_DEMO_INCIDENT_ID", raising=False)
        else:
            monkeypatch.setenv("WHICH_WAY_DEMO_INCIDENT_ID", pinned)
        return TestClient(create_app(storage, artifacts=public, fire_provider=None))

    def completed(api, scenario_id="scenario_demo_01"):
        if scenario_id == "scenario_demo_01":
            incident_id = incident(api)
        else:
            response = api.post("/api/incidents", json={"scenario_id": scenario_id})
            assert response.status_code == 201
            incident_id = response.json()["incident_id"]
        result = submit(api, incident_id, terminal).json()
        assert result["status"] == "completed", result
        return incident_id, result["forecast_id"]

    return client, completed, catalog, storage, public


def demo(api):
    response = api.get("/api/demo")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def unavailable(body, reason, selection):
    assert body == {
        "status": "unavailable", "reason": reason, "demonstration_only": True, "selection": selection,
        "scenario_id": None, "incident_id": None, "forecast_id": None, "manifest_url": None,
        "route_data_available": False,
    }


def test_fresh_and_pending_incidents_are_not_configured(env, check_openapi):
    client, *_ = env
    with client() as api:
        response = api.get("/api/demo")
        unavailable(demo(api), "not_configured", "latest_completed")
        check_openapi(api, response, "/api/demo", "getDemo")
        incident(api)
        unavailable(demo(api), "not_configured", "latest_completed")


def test_latest_completed_synthetic_forecast_is_selected_and_pin_overrides(env, check_openapi):
    client, completed, *_ = env
    with client() as api:
        older, older_forecast = completed(api)
        response = api.get("/api/demo")
        assert demo(api) == {
            "status": "available", "reason": None, "demonstration_only": True, "selection": "latest_completed",
            "scenario_id": "scenario_demo_01", "incident_id": older, "forecast_id": older_forecast,
            "manifest_url": f"/data/forecasts/{older_forecast}/manifest.json", "route_data_available": True,
        }
        check_openapi(api, response, "/api/demo", "getDemo")
        newer, newer_forecast = completed(api)
        body = demo(api)
        assert (body["incident_id"], body["forecast_id"]) == (newer, newer_forecast)
    with client(older) as api:
        body = demo(api)
        assert (body["status"], body["selection"], body["incident_id"], body["forecast_id"]) == (
            "available", "configured", older, older_forecast,
        )


@pytest.mark.parametrize(("pinned", "reason"), [
    ("bad id!", "configured_id_invalid"), ("incident_missing", "configured_incident_not_found"),
])
def test_invalid_or_unknown_pin(env, pinned, reason):
    client, completed, *_ = env
    with client() as api:
        completed(api)
    with client(pinned) as api:
        unavailable(demo(api), reason, "configured")


def test_historical_incidents_are_never_selected(env):
    client, completed, catalog, *_ = env
    with client() as api:
        synthetic, _ = completed(api)
        other, _ = completed(api, "scenario_copy_01")
        assert demo(api)["incident_id"] == other
        catalog["scenario_copy_01"] = historical(COPY)
        assert demo(api)["incident_id"] == synthetic
    with client(other) as api:
        unavailable(demo(api), "configured_incident_not_synthetic", "configured")


def test_pin_without_completed_forecast(env):
    client, completed, *_ = env
    with client() as api:
        completed(api)
        pending = incident(api)
    with client(pending) as api:
        unavailable(demo(api), "forecast_not_completed", "configured")


def test_corrupted_public_artifact_is_not_selected(env):
    client, completed, _, _, public = env
    with client() as api:
        incident_id, forecast_id = completed(api)
        (public / "forecasts" / forecast_id / "manifest.json").write_text("{}", encoding="utf-8")
        unavailable(demo(api), "not_configured", "latest_completed")
    with client(incident_id) as api:
        unavailable(demo(api), "forecast_not_completed", "configured")


def test_get_never_creates_incidents_and_post_is_rejected(env):
    client, completed, _, storage, _ = env

    def count():
        with closing(sqlite3.connect(storage / "incidents.sqlite3")) as connection:
            return connection.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]

    with client() as api:
        demo(api)
        assert count() == 0
        completed(api)
        before = count()
        for _ in range(3):
            demo(api)
        assert count() == before == 1
        assert api.post("/api/demo").status_code == 405
    with client("incident_missing") as api:
        demo(api)
        assert count() == 1
