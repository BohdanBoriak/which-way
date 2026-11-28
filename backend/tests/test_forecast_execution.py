import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from jsonschema import ValidationError

from app.engines.contracts import (
    DetectionResult, Engines, ForecastConfig, ForecastResult, HazardFrame, PlannerResult, RoadClockEdge,
)
from app.forecasts.artifacts import Artifact, Publication, build_artifacts
from app.forecasts.models import ForecastSnapshot, StartForecast
from app.forecasts.orchestrator import ForecastOrchestrator
from app.forecasts.publisher import ArtifactValidationError, ForecastPublisher
from app.forecasts.repository import ForecastRepository, InvalidTransition, JobConflict
from app.geodata.models import Polygon
from app.incidents import IncidentStore
from app.main import create_app
from app.scenarios import load_demo
from test_forecast_inputs import catalog_request, incident, synthetic_request


class UnknownArrival:
    def sample(self, x_m: float, y_m: float):
        return "insufficient_data"


def fake_engines(trace, fail_at=None, on_detect=None):
    def visit(stage):
        trace.append(stage)
        if stage == fail_at:
            raise RuntimeError(f"private traceback detail from {stage}")

    def detect(inputs, initial, reference_time):
        visit("detection")
        if on_detect is not None:
            on_detect()
        assert reference_time == inputs.forecast_reference_time
        return DetectionResult(
            (initial.geometry,), (initial.geometry,), (), inputs.bounds, (initial.source_id,), initial.provenance,
        )

    def forecast(detection, inputs, config):
        visit("forecast")
        assert detection.initial_hazard and detection.spread_seeds
        area = Polygon(type="Polygon", coordinates=[[
            (24.01, 49.01), (24.03, 49.01), (24.03, 49.03), (24.01, 49.01),
        ]])
        return ForecastResult(
            UnknownArrival(), inputs.metric_crs, inputs.bounds, config.reference_time, config.horizon_s,
            "test-engine", "1", (HazardFrame(0, area),), "synthetic",
        )

    def plan(modeled, roads, destinations, config):
        visit("planner")
        assert modeled.arrival_field.sample(0, 0) == "insufficient_data"
        assert config.reference_time == modeled.reference_time
        assert [item.verification_status for item in destinations] == ["demonstration"]
        return PlannerResult(
            tuple(RoadClockEdge(edge.edge_id, "unknown", None, None) for edge in roads.edges), "synthetic",
        )

    return Engines(detect, forecast, plan)


@pytest.fixture
def pipeline(tmp_path):
    store = IncidentStore(tmp_path / "private" / "incidents.sqlite3")
    store.initialize()
    repository = ForecastRepository(store.database)
    repository.initialize()
    publisher = ForecastPublisher(tmp_path / "public")
    return store, repository, publisher


def enqueue(pipeline, engines=None, incident_id=None):
    store, repository, publisher = pipeline
    scenario = load_demo()
    if incident_id is None:
        incident_id = store.create(scenario.inputs.scenario_id).incident_id
    worker = ForecastOrchestrator(repository, publisher, engines or Engines())
    accepted = worker.enqueue(incident_id, scenario, StartForecast.model_validate(catalog_request()))
    return worker, incident_id, accepted.forecast_id


def claim_for_publication(repository):
    job = repository.claim()
    assert job is not None
    for stage in ("forecast", "planner", "validation"):
        repository.advance(job.forecast_id, stage)
    request = StartForecast.model_validate_json(job.request_json)
    snapshot = ForecastSnapshot.model_validate_json(job.snapshot_json)
    inputs = snapshot.inputs
    config = ForecastConfig(request.forecast_reference_time, request.forecast_horizon_s, request.forecast_step_s)
    publication = Publication(job.forecast_id, job.incident_id, job.scenario_id, job.created_at, config)
    engines = fake_engines([])
    detected = engines.detection(inputs, snapshot.initial, config.reference_time)
    forecast = engines.forecast(detected, inputs, config)
    plan = engines.planner(forecast, inputs.road_network, snapshot.destinations, config)
    return publication, build_artifacts(publication, snapshot, detected, forecast, plan)


def test_http_202_and_missing_engine_failed(tmp_path, monkeypatch, check_openapi):
    finished = Event()
    original = ForecastRepository.fail

    def signal_failure(self, forecast_id, code, message):
        original(self, forecast_id, code, message)
        finished.set()

    monkeypatch.setattr(ForecastRepository, "fail", signal_failure)
    storage, public = tmp_path / "private", tmp_path / "public"
    with TestClient(create_app(storage, artifacts=public, engines=Engines())) as client:
        incident_id = incident(client)
        incident_url = f"/api/incidents/{incident_id}"
        accepted = client.post(incident_url + "/forecasts", json=synthetic_request())
        assert accepted.status_code == 202
        check_openapi(
            client, accepted, "/api/incidents/{incident_id}/forecasts", "startForecast", request=synthetic_request(),
        )
        assert accepted.headers["Cache-Control"] == "no-store"
        body = accepted.json()
        assert set(body) == {"forecast_id", "status"} and body["status"] == "pending"
        forecast_id = body["forecast_id"]
        record = ForecastRepository(storage / "incidents.sqlite3").get(forecast_id)
        assert record is not None and record.incident_id == incident_id
        assert ForecastSnapshot.model_validate_json(record.snapshot_json).inputs.wind.wind_speed_m_s == 8
        assert finished.wait(5)
        response = client.get(f"/api/forecasts/{forecast_id}")
        assert response.status_code == 200
        check_openapi(client, response, "/api/forecasts/{forecast_id}", "getForecast")
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json()["error"]["code"] == "engine_unavailable"
        state = client.get(incident_url)
        check_openapi(client, state, "/api/incidents/{incident_id}", "getIncident")
        assert state.headers["Cache-Control"] == "no-store"
        assert state.json()["forecast_id"] is None
        assert not public.exists()


def test_http_running_pending_conflict_and_completed(tmp_path, check_openapi):
    started, release = Event(), Event()
    trace = []

    def hold_detection():
        started.set()
        assert release.wait(5)

    storage, public = tmp_path / "private", tmp_path / "public"
    app = create_app(storage, artifacts=public, engines=fake_engines(trace, on_detect=hold_detection))
    with TestClient(app) as client:
        first, second = incident(client), incident(client)
        first_url = f"/api/incidents/{first}/forecasts"
        try:
            accepted = client.post(first_url, json=catalog_request())
            assert accepted.status_code == 202
            check_openapi(
                client, accepted, "/api/incidents/{incident_id}/forecasts", "startForecast", request=catalog_request(),
            )
            forecast_id = accepted.json()["forecast_id"]
            assert started.wait(5)
            running = client.get(f"/api/forecasts/{forecast_id}")
            assert running.json()["status"] == "running"
            check_openapi(client, running, "/api/forecasts/{forecast_id}", "getForecast")
            conflict = client.post(first_url, json=catalog_request())
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "forecast_in_progress"
            check_openapi(client, conflict, "/api/incidents/{incident_id}/forecasts", "startForecast")
            other = client.post(f"/api/incidents/{second}/forecasts", json=catalog_request())
            assert other.status_code == 202
            pending = client.get(f"/api/forecasts/{other.json()['forecast_id']}")
            assert pending.json()["status"] == "pending"
            check_openapi(client, pending, "/api/forecasts/{forecast_id}", "getForecast")
        finally:
            release.set()
    repository = ForecastRepository(storage / "incidents.sqlite3")
    assert repository.get(forecast_id).status == "completed"
    with TestClient(app) as client:
        status = client.get(f"/api/forecasts/{forecast_id}")
        assert status.status_code == 200
        check_openapi(client, status, "/api/forecasts/{forecast_id}", "getForecast")
        assert status.json()["manifest_url"] == f"/data/forecasts/{forecast_id}/manifest.json"
        assert client.get(f"/api/incidents/{first}").json()["forecast_id"] == forecast_id
    assert trace[0:3] == ["detection", "forecast", "planner"]


def test_concurrent_enqueue_is_constrained_by_sqlite(pipeline):
    store, repository, publisher = pipeline
    scenario = load_demo()
    incident_id = store.create(scenario.inputs.scenario_id).incident_id
    barrier = Barrier(2, timeout=5)

    def submit():
        worker = ForecastOrchestrator(repository, publisher, Engines())
        barrier.wait()
        try:
            return worker.enqueue(incident_id, scenario, StartForecast.model_validate(catalog_request()))
        except JobConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: submit(), range(2)))
    assert sum(result is not None for result in results) == 1
    assert repository.claim() is not None
    assert repository.claim() is None


def test_invalid_transitions_and_atomic_activation(pipeline):
    store, repository, publisher = pipeline
    _, incident_id, forecast_id = enqueue(pipeline)
    with pytest.raises(InvalidTransition):
        repository.advance(forecast_id, "planner")
    with pytest.raises(InvalidTransition):
        repository.complete(forecast_id, "/invalid")
    publication, artifacts = claim_for_publication(repository)
    with pytest.raises(InvalidTransition):
        repository.complete(forecast_id, "/invalid")
    with publisher.stage(publication, artifacts) as staged:
        repository.record_publication(forecast_id, staged.receipt)
        publisher.publish(forecast_id, staged)
    with closing(sqlite3.connect(store.database)) as connection, connection:
        connection.executescript("""
            CREATE TRIGGER reject_activation BEFORE UPDATE ON incidents
            BEGIN SELECT RAISE(ABORT, 'test rollback'); END;
        """)
        with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
            repository.complete(forecast_id, publication.url_prefix + "manifest.json")
        assert repository.get(forecast_id).status == "running"
        assert store.get(incident_id).forecast_id is None
        connection.execute("DROP TRIGGER reject_activation")
    repository.complete(forecast_id, publication.url_prefix + "manifest.json")
    completed = repository.get(forecast_id)
    assert completed.started_at and completed.finished_at and completed.status == "completed"
    assert store.get(incident_id).forecast_id == forecast_id
    with pytest.raises(InvalidTransition):
        repository.fail(forecast_id, "invalid", "Do not alter a completed result.")
    with pytest.raises(InvalidTransition):
        repository.complete(forecast_id, "/invalid")
    assert repository.get(forecast_id) == completed


@pytest.mark.parametrize(("failure", "last"), [
    ("detection", 1), ("forecast", 2), ("planner", 3),
])
def test_stage_failure_is_explicit_and_next_job_runs(pipeline, failure, last):
    _, repository, publisher = pipeline
    trace = []
    worker, _, forecast_id = enqueue(pipeline, fake_engines(trace, fail_at=failure))
    assert worker.run_next()
    assert trace == ["detection", "forecast", "planner"][:last]
    job = repository.get(forecast_id)
    assert (job.status, job.stage, job.error_code) == ("failed", failure, f"{failure}_failed")
    assert "private traceback" not in job.error_message
    assert not publisher.root.exists()
    next_worker, _, next_id = enqueue(pipeline, fake_engines([]))
    assert next_worker.run_next()
    assert next_worker.status(next_id).status == "completed"


def test_failed_publication_keeps_previous_forecast(pipeline, monkeypatch):
    store, repository, publisher = pipeline
    worker, incident_id, first = enqueue(pipeline, fake_engines([]))
    assert worker.run_next()
    old_manifest = publisher.root / "forecasts" / first / "manifest.json"
    baseline = old_manifest.read_bytes()

    def fail_publish(forecast_id, staged):
        assert repository.get(forecast_id).stage == "publication"
        assert store.get(incident_id).forecast_id == first
        raise OSError("test publication failure")

    monkeypatch.setattr(publisher, "publish", fail_publish)
    worker, _, second = enqueue(pipeline, fake_engines([]), incident_id)
    assert store.get(incident_id).forecast_id == first
    assert worker.run_next()
    assert worker.status(second).error.code == "publication_failed"
    assert store.get(incident_id).forecast_id == first
    assert old_manifest.read_bytes() == baseline
    assert not (publisher.root / "forecasts" / second).exists()
    assert not (publisher.root / ".staging" / second).exists()


@pytest.mark.parametrize("violation", ["missing", "extra", "duplicate", "reference", "frame", "winding", "version"])
def test_invalid_forecast_bundles_are_rejected(pipeline, violation):
    _, repository, publisher = pipeline
    enqueue(pipeline)
    publication, artifacts = claim_for_publication(repository)
    manifest, observations, hazard, *others = artifacts
    if violation == "missing":
        artifacts = (manifest, hazard, *others)
    elif violation == "extra":
        artifacts = (*artifacts, Artifact("extra.geojson", {}))
    elif violation == "duplicate":
        artifacts = (*artifacts, observations)
    elif violation == "reference":
        manifest.content["layers"][0]["url"] = publication.url_prefix + "../observations.geojson"
    elif violation == "frame":
        hazard.content["features"][0]["properties"]["offset_s"] = 1
    elif violation == "winding":
        ring = hazard.content["features"][0]["geometry"]["coordinates"][0]
        ring.reverse()
    else:
        manifest.content["schema_version"] = "1.1"
    with pytest.raises((ArtifactValidationError, ValidationError)):
        with publisher.stage(publication, artifacts):
            pytest.fail("Invalid bundle reached the publication stage")
    assert not (publisher.root / "forecasts" / publication.forecast_id).exists()


@pytest.mark.parametrize("name", ["../private.geojson", "/private.geojson", r"C:\private.geojson", "store.sqlite3"])
def test_publisher_rejects_unsafe_artifact_names(pipeline, name):
    _, repository, publisher = pipeline
    enqueue(pipeline)
    publication, artifacts = claim_for_publication(repository)
    with pytest.raises(ArtifactValidationError, match="unsupported artifact filename"):
        with publisher.stage(publication, (*artifacts, Artifact(name, {}))):
            pytest.fail("Unsafe filename reached the publication stage")


def test_publisher_rejects_symlinks(pipeline, tmp_path):
    _, repository, publisher = pipeline
    enqueue(pipeline)
    publication, artifacts = claim_for_publication(repository)
    private = tmp_path / "private" / "do-not-serve.geojson"
    private.write_text("private test file", encoding="utf-8")
    with publisher.stage(publication, artifacts) as staged:
        original = staged.directory / "hazard_forecast.geojson"
        original.unlink()
        try:
            original.symlink_to(private)
        except OSError as error:
            pytest.skip(f"File symlinks unavailable: {error}")
        with pytest.raises(ArtifactValidationError, match="regular, allowlisted files"):
            publisher.publish(publication.forecast_id, staged)
    assert private.read_text(encoding="utf-8") == "private test file"


def test_published_artifacts_are_immutable_and_match_canonical_schemas(pipeline):
    _, repository, publisher = pipeline
    _, _, forecast_id = enqueue(pipeline)
    publication, artifacts = claim_for_publication(repository)
    with publisher.stage(publication, artifacts) as staged:
        assert not (publisher.root / "forecasts" / forecast_id).exists()
        publisher.publish(forecast_id, staged)
        assert publisher.verified(forecast_id, json.dumps(staged.receipt))
    final = publisher.root / "forecasts" / forecast_id
    original = {file.name: file.read_bytes() for file in final.iterdir()}
    with pytest.raises(FileExistsError):
        with publisher.stage(publication, artifacts):
            pytest.fail("Completed forecast ID was accepted again")
    assert original == {file.name: file.read_bytes() for file in final.iterdir()}
    assert json.loads(original["manifest.json"])["schema_version"] == "1.0"
    project = Path(__file__).resolve().parents[2]
    for name in ("forecast-manifest.schema.json", "geojson.schema.json"):
        canonical = project / "contracts" / "schemas" / name
        packaged = project / "backend" / "app" / "forecasts" / "schemas" / name
        assert canonical.read_bytes() == packaged.read_bytes()


def test_restart_resumes_pending_and_fails_running_without_valid_publication(pipeline, monkeypatch):
    store, repository, publisher = pipeline
    _, first_incident, first = enqueue(pipeline)
    assert repository.claim().forecast_id == first
    _, second_incident, second = enqueue(pipeline)
    unfinished = publisher.root / ".staging" / first
    unrelated = publisher.root / "forecasts" / "untracked"
    for directory in (unfinished, unrelated):
        directory.mkdir(parents=True)
        (directory / "hazard.geojson").write_text("partial or untracked", encoding="utf-8")

    finished = Event()
    original = ForecastRepository.complete

    def signal_completion(self, forecast_id, manifest_url):
        original(self, forecast_id, manifest_url)
        finished.set()

    monkeypatch.setattr(ForecastRepository, "complete", signal_completion)
    app = create_app(store.database.parent, artifacts=publisher.root, engines=fake_engines([]))
    with TestClient(app) as client:
        assert finished.wait(5)
        assert client.get(f"/api/forecasts/{first}").json()["error"]["code"] == "job_interrupted"
        assert client.get(f"/api/forecasts/{second}").json()["status"] == "completed"
    assert store.get(first_incident).forecast_id is None
    assert store.get(second_incident).forecast_id == second
    assert (unfinished / "hazard.geojson").read_text(encoding="utf-8") == "partial or untracked"
    assert (unrelated / "hazard.geojson").read_text(encoding="utf-8") == "partial or untracked"


@pytest.mark.parametrize("valid", [True, False])
def test_restart_reconciles_publication_receipt(pipeline, valid):
    store, repository, publisher = pipeline
    _, incident_id, forecast_id = enqueue(pipeline)
    publication, artifacts = claim_for_publication(repository)
    with publisher.stage(publication, artifacts) as staged:
        repository.record_publication(forecast_id, staged.receipt)
        publisher.publish(forecast_id, staged)
    assert store.get(incident_id).forecast_id is None
    if not valid:
        (publisher.root / "forecasts" / forecast_id / "observations.geojson").unlink()
    worker = ForecastOrchestrator(repository, publisher, Engines())
    worker.recover()
    if valid:
        assert worker.status(forecast_id).status == "completed"
        assert store.get(incident_id).forecast_id == forecast_id
    else:
        assert worker.status(forecast_id).error.code == "job_interrupted"
        assert store.get(incident_id).forecast_id is None
        assert len(list((publisher.root / ".quarantine").iterdir())) == 1


@pytest.mark.parametrize("damage", ["missing", "modified"])
def test_restart_marks_completed_integrity_failure_and_restores_previous(pipeline, damage):
    store, repository, publisher = pipeline
    worker, incident_id, previous = enqueue(pipeline, fake_engines([]))
    assert worker.run_next()
    worker, _, recent = enqueue(pipeline, fake_engines([]), incident_id)
    assert worker.run_next()
    before = repository.get(recent)
    assert store.get(incident_id).forecast_id == recent
    final = publisher.root / "forecasts" / recent
    if damage == "missing":
        (final / "manifest.json").unlink()
    else:
        (final / "manifest.json").write_text("corruption", encoding="utf-8")
    new_worker = ForecastOrchestrator(repository, publisher, Engines())
    new_worker.recover()
    assert new_worker.status(recent).error.code == "artifact_integrity_error"
    assert store.get(incident_id).forecast_id == previous
    assert new_worker.status(previous).status == "completed"
    after = repository.get(recent)
    assert after.integrity_failed_at
    assert replace(after, integrity_failed_at=None) == before
    assert not final.exists()
