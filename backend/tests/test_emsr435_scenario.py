"""The bundled historical EMSR435 replay: loading, validity and one full API run."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.jsonschema import DRAFT202012
from shapely.geometry import shape

from app.engines.contracts import ForecastConfig
from app.engines.destinations import eligible_destination, unique_nodes
from app.engines.detection import detect
from app.engines.forecast import UnconfiguredSpreadRates, forecast
from app.main import create_app
from app.scenarios import load_bundled_historical, load_demo, load_scenarios


SCHEMAS = Path(__file__).resolve().parents[2] / "contracts" / "schemas"


@pytest.fixture(scope="module")
def scenario():
    loaded = load_bundled_historical()
    assert loaded is not None
    return loaded


def test_bundle_is_a_valid_historical_scenario(scenario, tmp_path) -> None:
    inputs = scenario.inputs
    assert inputs.scenario_id == "scenario_emsr435"
    assert inputs.scenario_type == "historical"
    assert "scenario_emsr435" in load_scenarios(tmp_path)
    assert all(source.provenance == "observed" for source in inputs.sources)
    assert all(source.available_by(inputs.forecast_reference_time) for source in inputs.sources)
    assert inputs.wind.valid_at == inputs.forecast_reference_time
    assert inputs.spread_rate_assumption is not None and "ASSUMPTION" in inputs.spread_rate_assumption.basis
    kinds = {item.observation_type for item in inputs.observations}
    assert kinds == {"active_fire", "burned_area"}
    for item in inputs.observations:
        assert item.provenance == "observed" and item.received_at is not None
        assert shape(item.geometry.model_dump(mode="json")).is_valid
    edges = inputs.road_network.edges
    driving = [edge for edge in edges if "driving" in edge.modes]
    assert 100 <= len(driving) <= 5000 and len(edges) <= 8000
    assert any(edge.modes == {"walking"} and edge.tags.get("highway") == "footway" for edge in edges)
    assert all(edge.walking_time_s is not None for edge in edges if "walking" in edge.modes)
    nodes = unique_nodes(inputs.road_network)
    driving_nodes = {node for edge in driving for node in (edge.from_node_id, edge.to_node_id)}
    for location in (*scenario.demonstration_start_positions, *scenario.evacuation_points):
        assert nodes.get(location.position.coordinates) in driving_nodes
    assert [item.destination_id for item in scenario.evacuation_points] == [
        "destination_emsr435_leliv", "destination_emsr435_prypiat", "destination_emsr435_chornobyl2",
    ]
    assert [item.id for item in scenario.demonstration_start_positions] == [
        "start_emsr435_kopachi", "start_emsr435_yaniv", "start_emsr435_novoshepelychi",
    ]
    for destination in scenario.evacuation_points:
        assert destination.verification_status == "unverified" and destination.provenance == "observed"
    detail = scenario.detail()
    assert any(item.observation_id.startswith("emsr435_flame") for item in detail.initial_observations)


def test_unverified_destinations_are_eligible_only_for_real_scenarios(scenario) -> None:
    destination = scenario.evacuation_points[0]
    assert eligible_destination(destination, "historical")
    assert eligible_destination(destination, "current")
    assert not eligible_destination(destination, "synthetic")


def test_spread_assumption_applies_only_to_real_scenarios(scenario) -> None:
    inputs = scenario.inputs
    initial = next(item for item in inputs.observations if item.observation_type == "active_fire")
    config = ForecastConfig(inputs.forecast_reference_time, 3600, 1800)
    result = forecast(detect(inputs, initial, config.reference_time), inputs, config)
    assumed = inputs.spread_rate_assumption
    assert result.metadata.rate_basis == "scenario_assumption"
    assert (result.metadata.rates.head_m_s, result.metadata.rates.back_m_s) == (assumed.head_m_s, assumed.back_m_s)
    assert any("scenario assumption" in item for item in result.limitations)

    without = inputs.model_copy(update={"spread_rate_assumption": None})
    with pytest.raises(UnconfiguredSpreadRates):
        forecast(detect(without, initial, config.reference_time), without, config)

    demo = load_demo().inputs
    demo_with = demo.model_copy(update={"spread_rate_assumption": assumed})
    seed = demo.observations[0]
    demo_config = ForecastConfig(demo.forecast_reference_time, 3600, 1800)
    plain = forecast(detect(demo, seed, demo_config.reference_time), demo, demo_config)
    ignored = forecast(detect(demo_with, seed, demo_config.reference_time), demo_with, demo_config)
    assert plain.metadata.rate_basis == ignored.metadata.rate_basis == "synthetic_wind_experiment"
    assert plain.metadata.rates == ignored.metadata.rates


def _manifest_validator() -> Draft202012Validator:
    registry = Registry().with_resources(
        (path.as_uri(), DRAFT202012.create_resource(json.loads(path.read_bytes()))) for path in SCHEMAS.glob("*.json")
    )
    return Draft202012Validator(
        {"$ref": (SCHEMAS / "forecast-manifest.schema.json").as_uri()}, registry=registry, format_checker=FormatChecker(),
    )


def test_full_historical_run_forecasts_and_routes(tmp_path, check_openapi) -> None:
    public = tmp_path / "public"
    with TestClient(create_app(tmp_path / "private", artifacts=public)) as client:
        assert "scenario_emsr435" in {item["scenario_id"] for item in client.get("/api/scenarios").json()}
        detail = client.get("/api/scenarios/scenario_emsr435")
        check_openapi(client, detail, "/api/scenarios/{scenario_id}", "getScenario")
        detail = detail.json()
        option = next(item for item in detail["initial_observations"] if item["observation_id"].startswith("emsr435_flame"))
        incident = client.post("/api/incidents", json={"scenario_id": "scenario_emsr435"}).json()
        command = {
            "initial_observation": {"kind": "catalog_observation", "observation_id": option["observation_id"], "source_id": option["source_id"]},
            "forecast_reference_time": detail["reference_time"], "forecast_horizon_s": 21600, "forecast_step_s": 1800,
        }
        accepted = client.post(f"/api/incidents/{incident['incident_id']}/forecasts", json=command)
        assert accepted.status_code == 202, accepted.json()
        forecast_id = accepted.json()["forecast_id"]
        deadline = time.monotonic() + 180
        while (status := client.get(f"/api/forecasts/{forecast_id}").json())["status"] not in ("completed", "failed"):
            assert time.monotonic() < deadline
            time.sleep(0.25)
        assert status["status"] == "completed", status

        manifest = json.loads((public / "forecasts" / forecast_id / "manifest.json").read_bytes())
        _manifest_validator().validate(manifest)
        assert manifest["scenario_type"] == "historical"
        assert {layer["role"] for layer in manifest["layers"]} >= {"observations", "hazard_forecast", "road_clock"}
        for layer in manifest["layers"]:
            data = json.loads((public / "forecasts" / forecast_id / Path(layer["url"]).name).read_bytes())
            assert data["type"] == "FeatureCollection"

        starts = {item["id"]: item for item in detail["demonstration_start_positions"]}
        outcomes = {}
        for identifier, start in starts.items():
            body = {
                "incident_id": incident["incident_id"], "forecast_id": forecast_id, "origin": start["position"],
                "departure_time": detail["reference_time"], "travel_mode": "driving",
            }
            response = client.post("/api/routes", json=body)
            check_openapi(client, response, "/api/routes", "calculateRoute", request=body)
            outcomes[identifier] = response.json()
        found = outcomes["start_emsr435_novoshepelychi"]
        assert found["status"] == "route_found", found
        assert found["destination"]["verification_status"] == "unverified"
        assert any("not officially verified" in warning for warning in found["warnings"])
        assert all(item["status"] in ("route_found", "no_route", "insufficient_data") for item in outcomes.values())
        assert all(item.get("reason") for item in outcomes.values() if item["status"] != "route_found")
        # Structured risk mirrors the warnings: a real, unverified destination is informational only.
        assert found["risk"]["level"] == "safe", found["risk"]
        assert [item["code"] for item in found["risk"]["reasons"]] == ["outside_modeled_spread", "unverified_destination"]
        # Route summary: OSM road classes along the route, and metres from the modeled fire and the detections.
        summary = found["route_summary"]
        assert abs(sum(item["distance_m"] for item in summary["road_types"]) - found["distance_m"]) <= 1
        assert {item["type"] for item in summary["road_types"]} <= {"paved_road", "unpaved_road", "path", "steps"}
        assert 1000 < summary["min_distance_to_fire_m"] <= summary["destination_distance_to_fire_m"]
        kopachi = outcomes["start_emsr435_kopachi"]
        assert kopachi["status"] == "no_route", kopachi
        assert kopachi["risk"]["level"] == "unsafe"
        assert kopachi["risk"]["reasons"][0]["code"] == "no_route"
        assert kopachi["risk"]["reasons"][0]["message"] == kopachi["reason"]
        assert all("risk" in item for item in outcomes.values())

        # Points off the graph (a tapped map position or a GPS fix) attach to the nearest drivable road node.
        attached = {}
        for identifier, start in starts.items():
            lon, lat = start["position"]["coordinates"]
            body = {
                "incident_id": incident["incident_id"], "forecast_id": forecast_id,
                "origin": {"type": "Point", "coordinates": [lon + 0.003, lat + 0.002]},
                "departure_time": detail["reference_time"], "travel_mode": "driving",
            }
            response = client.post("/api/routes", json=body)
            check_openapi(client, response, "/api/routes", "calculateRoute", request=body)
            attached[identifier] = response.json()
        assert all(0 < item["origin_attachment_m"] <= 1500 for item in attached.values()), attached
        assert any(item["status"] == "route_found" for item in attached.values()), attached
        assert all(any(w.startswith("Start attached") for w in item["warnings"]) for item in attached.values())
        assert all(
            any(reason["code"] == "access_leg_unevaluated" for reason in item["risk"]["reasons"]) for item in attached.values()
        )
        far = {**body, "origin": {"type": "Point", "coordinates": [31.5, 52.5]}}
        outside = client.post("/api/routes", json=far).json()
        assert outside["status"] == "insufficient_data" and "origin_outside_road_network" in outside["reason"]
        assert outside["risk"]["reasons"][0]["code"] == "origin_outside_road_network"
