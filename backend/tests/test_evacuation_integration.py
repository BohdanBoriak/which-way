import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.engines.contracts import Engines
from app.forecasts.artifacts import build_artifacts
from app.forecasts.repository import ForecastRepository
from app.main import create_app
from test_forecast_inputs import incident
from test_road_clock_integration import submit, terminal
from test_routes_api import request_for


def forecast(client, incident_id, terminal):
    row = submit(client, incident_id, terminal).json()
    assert row["status"] == "completed", row
    return row["forecast_id"]


def test_preview_lifecycle_uses_new_id_and_pins_margin_across_restart(tmp_path, terminal, monkeypatch, check_openapi):
    storage, public = tmp_path / "private", tmp_path / "public"
    bundles = public / "forecasts"
    with TestClient(create_app(storage, artifacts=public)) as client:
        incident_id = incident(client)
        original_id = forecast(client, incident_id, terminal)
        default = client.post("/api/routes?include_explanation=true", json=request_for(incident_id, original_id))
        assert default.status_code == 200 and "explanation" not in default.json()
    original = (bundles / original_id / "manifest.json").read_bytes()
    assert json.loads(original)["schema_version"] == "1.0"

    monkeypatch.setenv("WHICH_WAY_EVACUATION_PREVIEW", "1")
    monkeypatch.setenv("WHICH_WAY_ROUTING_MARGIN_S", "60")
    with TestClient(create_app(storage, artifacts=public)) as client:
        preview_id = forecast(client, incident_id, terminal)
        assert original_id != preview_id and client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == preview_id
        assert "include_explanation" not in json.dumps(client.get("/openapi.json").json()["paths"]["/api/routes"])
        command = request_for(incident_id, preview_id)
        standard = client.post("/api/routes", json=command)
        check_openapi(client, standard, "/api/routes", "calculateRoute", request=command)
        preview = client.post("/api/routes?include_explanation=true", json=command)
        assert preview.status_code == 200 and preview.headers["Cache-Control"] == "no-store"
        body = preview.json()
        explanation = body.pop("explanation")
        assert body == standard.json() and explanation["destination_id"] == body["destination"]["destination_id"]
        assert body["risk"]["level"] in ("safe", "caution", "unsafe")  # the explanation path keeps the risk summary
        assert [item["strategy"] for item in explanation["comparisons"]] == ["fastest", "static", "adaptive"]
        assert {item["outcome"] for item in explanation["comparisons"]} == {"route_found"}
        assert {item["duration_s"] for item in explanation["comparisons"]} == {132}

    folder = bundles / preview_id
    manifest = json.loads((folder / "manifest.json").read_bytes())
    assert manifest["schema_version"] == "1.1"
    assert "analytics" not in manifest and not any(layer["role"] == "critical_roads" for layer in manifest["layers"])
    layer = next(layer for layer in manifest["layers"] if layer["role"] == "evacuation_deadlines")
    assert layer["temporal"] == {"kind": "latest_departure"} and layer["provenance"] == ["synthetic"]
    assert layer["url"] == f"/data/forecasts/{preview_id}/evacuation-deadlines.geojson"
    clock = json.loads((folder / "evacuation-deadlines.geojson").read_bytes())
    assert clock["forecast_id"] == preview_id
    assert {
        feature["properties"]["node_id"]: feature["properties"]["latest_departure_time"] for feature in clock["features"]
    } == {"demo_node_1": "2026-11-27T12:35:10Z", "demo_node_2": "2026-11-27T12:35:55Z", "demo_node_3": "2026-11-27T12:37:21Z"}
    assert {feature["properties"]["status"] for feature in clock["features"]} == {"deadline_known"}
    assert (bundles / original_id / "manifest.json").read_bytes() == original

    monkeypatch.setenv("WHICH_WAY_ROUTING_MARGIN_S", "120")
    with TestClient(create_app(storage, artifacts=public, engines=Engines())) as restarted:
        assert restarted.get(f"/api/forecasts/{preview_id}").json()["status"] == "completed"
        assert restarted.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == preview_id
        repository = ForecastRepository(storage / "incidents.sqlite3")
        assert repository.load_road_clock(preview_id).snapshot.evacuation_preview_margin_s == 60
        for departure, outcome in [("12:35:10", "route_found"), ("12:35:11", "no_route")]:
            command = request_for(incident_id, preview_id, departure_time=f"2026-11-27T{departure}Z")
            result = restarted.post("/api/routes?include_explanation=true", json=command).json()
            assert result["status"] == outcome
            assert any("60 s" in line for line in result["warnings"])
            if outcome == "no_route":
                comparison = result["explanation"]["comparisons"][0]
                constraint = comparison["first_blocking_constraint"]
                assert constraint["code"] == "hazard_deadline" and constraint["edge_id"] == "demo_edge_2_3"
                assert constraint["exit_time"] == "2026-11-27T12:37:22.500000Z"
                assert constraint["margin_s"] == 60


def test_publisher_packaged_preview_schemas_are_identical_to_canonical():
    root = Path(__file__).resolve().parents[2]
    for name in ("forecast-manifest-1.1.schema.json", "evacuation-layers.schema.json"):
        assert (root / "contracts" / "schemas" / name).read_bytes() == (
            root / "backend" / "app" / "forecasts" / "schemas" / name
        ).read_bytes()


@pytest.mark.parametrize("fault", [
    "missing_node", "duplicate_node", "coordinate", "future", "forecast_id",
    "provenance", "source", "misdirected_road", "destination", "missing_layer",
])
def test_preview_publisher_rejects_cross_file_mismatch(tmp_path, terminal, monkeypatch, fault):
    monkeypatch.setenv("WHICH_WAY_EVACUATION_PREVIEW", "1")

    def break_artifact(*args):
        items = build_artifacts(*args)
        by_name = {item.filename: item.content for item in items}
        points = by_name["evacuation-deadlines.geojson"]["features"]
        manifest = by_name["manifest.json"]
        layer = next(layer for layer in manifest["layers"] if layer["role"] == "evacuation_deadlines")
        if fault == "missing_node":
            points.pop()
        elif fault == "duplicate_node":
            points.append(points[0])
        elif fault == "coordinate":
            points[0]["geometry"]["coordinates"] = [24.012, 49.011]
        elif fault == "future":
            points[0]["properties"]["latest_departure_time"] = "2026-11-27T13:00:01Z"
        elif fault == "forecast_id":
            points[0]["properties"]["forecast_id"] = "unrelated_forecast"
        elif fault == "provenance":
            points[0]["properties"]["provenance"] = "modeled"
        elif fault == "source":
            layer["source_ids"] = ["unrelated_source"]
        elif fault == "misdirected_road":
            road = by_name["road_clock.geojson"]["features"][0]["geometry"]
            road["coordinates"] = tuple(reversed(road["coordinates"]))
        elif fault == "destination":
            by_name["evacuation_points.geojson"]["features"][0]["geometry"]["coordinates"] = [24.012, 49.011]
        else:
            manifest["layers"].remove(layer)
        return items

    monkeypatch.setattr("app.forecasts.orchestrator.build_artifacts", break_artifact)
    public = tmp_path / "public"
    with TestClient(create_app(tmp_path / "private", artifacts=public)) as client:
        incident_id = incident(client)
        status = submit(client, incident_id, terminal).json()
        assert status["status"] == "failed" and status["error"]["code"] == "artifact_validation_failed"
        assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] is None
    assert not (public / "forecasts" / status["forecast_id"]).exists()
