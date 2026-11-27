import json
from threading import Event

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import shape

from app import main
from app.engines.contracts import Engines, ForecastResult, HazardFrame, PlannerResult, RoadClockEdge
from app.engines.detection import InsufficientSpreadSeeds, detect
from app.forecasts.models import ForecastSnapshot
from app.forecasts.repository import ForecastRepository
from app.geodata.models import MultiPolygon, Polygon
from app.scenarios import ScenarioDefinition, load_demo
from test_forecast_execution import UnknownArrival
from test_forecast_inputs import catalog_request, incident


SHELL = ((24.01, 49.01), (24.03, 49.01), (24.03, 49.03), (24.01, 49.03), (24.01, 49.01))
HOLE = ((24.014, 49.014), (24.014, 49.018), (24.018, 49.018), (24.018, 49.014), (24.014, 49.014))
SECOND_SHELL = ((24.002, 49.002), (24.008, 49.002), (24.008, 49.008), (24.002, 49.008), (24.002, 49.002))
SECOND_HOLE = ((24.003, 49.003), (24.003, 49.005), (24.005, 49.005), (24.005, 49.003), (24.003, 49.003))


@pytest.fixture
def terminal_job(monkeypatch):
    finished = Event()

    def watch(write):
        def signal(self, *args):
            write(self, *args)
            finished.set()
        return signal

    monkeypatch.setattr(ForecastRepository, "complete", watch(ForecastRepository.complete))
    monkeypatch.setattr(ForecastRepository, "fail", watch(ForecastRepository.fail))
    return finished


def historical_scene(geometry, observation_type="active_fire"):
    payload = load_demo().model_dump()
    inputs = payload["inputs"]
    inputs["scenario_type"] = "historical"
    inputs["sources"][0].update(provenance="observed", availability_evidence="Test-only availability record")
    inputs["observations"][0].update(provenance="observed", observation_type=observation_type, geometry=geometry)
    payload["evacuation_points"] = ()
    return ScenarioDefinition.model_validate(payload)


def submit(client):
    incident_id = incident(client)
    accepted = client.post(f"/api/incidents/{incident_id}/forecasts", json=catalog_request())
    assert accepted.status_code == 202
    return incident_id, accepted.json()["forecast_id"]


def model_result(inputs, config, geometry):
    return ForecastResult(
        UnknownArrival(), inputs.metric_crs, inputs.bounds, config.reference_time, config.horizon_s,
        "test-only-model", "1", (HazardFrame(0, geometry),), "modeled",
    )


def plan_stub(forecast, roads, destinations, config):
    return PlannerResult(
        tuple(RoadClockEdge(edge.edge_id, "unknown", None, None) for edge in roads.edges), "modeled",
    )


@pytest.mark.parametrize(("published_shape", "source_shape"), [
    (
        Polygon(type="Polygon", coordinates=(SHELL, HOLE)),
        Polygon(type="Polygon", coordinates=(SHELL[::-1], HOLE[::-1])),
    ),
    (
        MultiPolygon(type="MultiPolygon", coordinates=((SHELL, HOLE), (SECOND_SHELL, SECOND_HOLE))),
        MultiPolygon(type="MultiPolygon", coordinates=((SHELL[::-1], HOLE[::-1]), (SECOND_SHELL[::-1], SECOND_HOLE[::-1]))),
    ),
], ids=["polygon-with-hole", "multipolygon-with-holes"])
def test_r10_published_geojson_normalizes_winding_and_preserves_evidence(
    published_shape, source_shape, tmp_path, monkeypatch, terminal_job,
):
    scenario = historical_scene(source_shape)
    before = scenario.model_dump()
    monkeypatch.setattr(main, "load_scenarios", lambda _: {scenario.inputs.scenario_id: scenario})
    evidence = []

    def forecast_stub(detection, inputs, config):
        evidence.append(detection)
        assert detection.spread_seeds == (source_shape,)
        return model_result(inputs, config, detection.spread_seeds[0])

    private, public = tmp_path / "private", tmp_path / "public"
    engines = Engines(detection=detect, forecast=forecast_stub, planner=plan_stub)
    with TestClient(main.create_app(private, artifacts=public, engines=engines)) as client:
        incident_id, forecast_id = submit(client)
        assert terminal_job.wait(5)
        result = client.get(f"/api/forecasts/{forecast_id}").json()
        assert result["status"] == "completed", result
        assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == forecast_id

    raw = source_shape.model_dump(mode="json")
    expected = published_shape.model_dump(mode="json")
    assert len(evidence) == 1
    assert evidence[0].initial_hazard == evidence[0].spread_seeds == (source_shape,)
    assert scenario.model_dump() == before
    job = ForecastRepository(private / "incidents.sqlite3").get(forecast_id)
    snapshot = ForecastSnapshot.model_validate_json(job.snapshot_json)
    assert snapshot.initial.geometry.model_dump(mode="json") == raw

    bundle = public / "forecasts" / forecast_id
    for filename in ("observations.geojson", "hazard_forecast.geojson"):
        collection = json.loads((bundle / filename).read_bytes())
        geometry = collection["features"][0]["geometry"]
        assert geometry == expected
        assert shape(geometry).equals(shape(raw))


def test_r10_serialization_rejects_invalid_polygon_instead_of_repairing_it(tmp_path, monkeypatch, terminal_job):
    scenario = historical_scene(Polygon(type="Polygon", coordinates=(SHELL, HOLE)))
    monkeypatch.setattr(main, "load_scenarios", lambda _: {scenario.inputs.scenario_id: scenario})
    crossing = Polygon(type="Polygon", coordinates=(
        ((24.01, 49.01), (24.026, 49.01), (24.01, 49.03), (24.03, 49.03), (24.01, 49.01)),
    ))
    assert not shape(crossing.model_dump(mode="json")).is_valid

    def forecast_stub(detection, inputs, config):
        return model_result(inputs, config, crossing)

    private, public = tmp_path / "private", tmp_path / "public"
    engines = Engines(detection=detect, forecast=forecast_stub, planner=plan_stub)
    with TestClient(main.create_app(private, artifacts=public, engines=engines)) as client:
        _, forecast_id = submit(client)
        assert terminal_job.wait(5)
        result = client.get(f"/api/forecasts/{forecast_id}").json()
        assert result["status"] == "failed"
        assert result["error"]["code"] == "artifact_validation_failed"
    assert not public.exists()


@pytest.mark.parametrize("internal_detail", [False, True], ids=["real-detection", "private-detail-redacted"])
def test_r13_insufficient_seeds_is_persisted_and_public_without_artifacts(
    internal_detail, tmp_path, monkeypatch, terminal_job, check_openapi,
):
    scenario = historical_scene(Polygon(type="Polygon", coordinates=(SHELL, HOLE)), "burned_area")
    monkeypatch.setattr(main, "load_scenarios", lambda _: {scenario.inputs.scenario_id: scenario})

    def raw_detection(inputs, initial, reference_time):
        try:
            return detect(inputs, initial, reference_time)
        except InsufficientSpreadSeeds as error:
            raise InsufficientSpreadSeeds("Internal details from /private/source.json") from error

    def unexpected_stage(*args):
        raise AssertionError("Detection must halt before Forecast and Planner")

    private, public = tmp_path / "private", tmp_path / "public"
    engines = Engines(detection=raw_detection if internal_detail else detect, forecast=unexpected_stage, planner=unexpected_stage)
    with TestClient(main.create_app(private, artifacts=public, engines=engines)) as client:
        incident_id, forecast_id = submit(client)
        assert terminal_job.wait(5)
        response = client.get(f"/api/forecasts/{forecast_id}")
        result = response.json()
        assert response.status_code == 200 and result["status"] == "failed", result
        assert result["error"] == {
            "code": "insufficient_spread_seeds",
            "message": "The selected observation supplies no confirmed evidence for spread initialization.",
        }
        check_openapi(client, response, "/api/forecasts/{forecast_id}", "getForecast")
        assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] is None
    job = ForecastRepository(private / "incidents.sqlite3").get(forecast_id)
    assert (job.status, job.stage) == ("failed", "detection")
    assert job.error_code == result["error"]["code"]
    assert job.error_message == result["error"]["message"]
    assert not public.exists()
