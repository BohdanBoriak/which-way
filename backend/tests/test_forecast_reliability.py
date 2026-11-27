import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Event

import pytest
from fastapi.testclient import TestClient

from app.forecasts import orchestrator as worker_module
from app.forecasts.models import StartForecast
from app.forecasts.orchestrator import ForecastOrchestrator
from app.forecasts.repository import ForecastRepository
from app.main import create_app
from app.scenarios import load_demo
from test_forecast_execution import enqueue, fake_engines, pipeline
from test_forecast_inputs import catalog_request, incident


def sqlite_error(code=sqlite3.SQLITE_BUSY):
    error = sqlite3.OperationalError("Injected SQLite failure")
    error.sqlite_errorcode = code
    return error


def wait_for_completion(worker, finished):
    worker.start()
    try:
        assert finished.wait(5)
    finally:
        worker.stop()


@pytest.mark.parametrize("damage_after_attempt", [False, True])
def test_finalization_retries_only_after_checking_persisted_receipt(pipeline, monkeypatch, damage_after_attempt):
    store, repository, publisher = pipeline
    trace, completed, checks, published = [], [], [], []
    finished = Event()
    worker, incident_id, forecast_id = enqueue(pipeline, fake_engines(trace))
    manifest = publisher.root / "forecasts" / forecast_id / "manifest.json"
    original_complete = repository.complete
    original_verified = publisher.verified
    original_publish = publisher.publish
    original_fail = repository.fail

    def complete(item, url):
        completed.append(item)
        if len(completed) == 1:
            if damage_after_attempt:
                manifest.write_text("damaged between attempts", encoding="utf-8")
            raise sqlite_error()
        original_complete(item, url)
        finished.set()

    def verified(item, receipt):
        assert receipt == repository.get(item).receipt_json
        checks.append(item)
        return original_verified(item, receipt)

    def publish(item, staged):
        original_publish(item, staged)
        published.append(manifest.read_bytes())

    def fail(item, code, message):
        original_fail(item, code, message)
        finished.set()

    monkeypatch.setattr(repository, "complete", complete)
    monkeypatch.setattr(repository, "fail", fail)
    monkeypatch.setattr(publisher, "verified", verified)
    monkeypatch.setattr(publisher, "publish", publish)
    wait_for_completion(worker, finished)

    assert trace == ["detection", "forecast", "planner"]
    assert checks == [forecast_id] * 2
    assert len(published) == 1
    if damage_after_attempt:
        assert completed == [forecast_id]
        assert repository.get(forecast_id).error_code == "job_interrupted"
        assert store.get(incident_id).forecast_id is None
        assert not manifest.exists()
    else:
        assert completed == [forecast_id] * 2
        assert repository.get(forecast_id).status == "completed"
        assert store.get(incident_id).forecast_id == forecast_id
        assert manifest.read_bytes() == published[0]


def test_finalization_reconciles_after_retry_budget_is_exhausted(pipeline, monkeypatch, caplog):
    store, repository, _ = pipeline
    trace, attempts, waits = [], [], []
    paused, storage_restored, finished = Event(), Event(), Event()
    worker, incident_id, forecast_id = enqueue(pipeline, fake_engines(trace))
    original_complete = repository.complete
    original_wait = worker._stop.wait

    def sqlite_unavailable(item, url):
        attempts.append(item)
        if not storage_restored.is_set():
            raise sqlite_error(sqlite3.SQLITE_IOERR_WRITE)
        original_complete(item, url)
        finished.set()

    def controlled_wait(delay):
        waits.append(delay)
        if delay == worker_module.DB_RECHECK_INTERVAL:
            paused.set()
            assert storage_restored.wait(5)
        return original_wait(0)

    monkeypatch.setattr(repository, "complete", sqlite_unavailable)
    monkeypatch.setattr(worker._stop, "wait", controlled_wait)
    worker.start()
    try:
        assert paused.wait(5)
        assert "exhausted SQLite retries" in caplog.text
        assert repository.get(forecast_id).status == "running"
        assert store.get(incident_id).forecast_id is None
        storage_restored.set()
        assert finished.wait(5)
    finally:
        storage_restored.set()
        worker.stop()
    assert waits == [*worker_module.DB_RETRY_DELAYS, worker_module.DB_RECHECK_INTERVAL]
    assert len(attempts) == len(waits) + 1
    assert trace == ["detection", "forecast", "planner"]
    assert store.get(incident_id).forecast_id == forecast_id


@pytest.mark.parametrize("claimed_before_error", [False, True])
def test_worker_reconciles_transient_claim_error_and_completes_next_job(pipeline, monkeypatch, claimed_before_error):
    store, repository, _ = pipeline
    trace = []
    finished = Event()
    worker, first_incident, first_id = enqueue(pipeline, fake_engines(trace))
    _, second_incident, second_id = enqueue(pipeline)
    original_claim = repository.claim
    original_complete = repository.complete
    first_claim = True

    def claim():
        nonlocal first_claim
        if first_claim:
            first_claim = False
            if claimed_before_error:
                assert original_claim().forecast_id == first_id
            raise sqlite_error(sqlite3.SQLITE_LOCKED)
        return original_claim()

    def complete(item, url):
        original_complete(item, url)
        if item == second_id:
            finished.set()

    monkeypatch.setattr(repository, "claim", claim)
    monkeypatch.setattr(repository, "complete", complete)
    wait_for_completion(worker, finished)
    if claimed_before_error:
        assert repository.get(first_id).error_code == "job_interrupted"
        assert store.get(first_incident).forecast_id is None
        assert trace == ["detection", "forecast", "planner"]
    else:
        assert store.get(first_incident).forecast_id == first_id
        assert trace == ["detection", "forecast", "planner"] * 2
    assert store.get(second_incident).forecast_id == second_id


@pytest.mark.parametrize("committed_before_error", [False, True])
def test_failure_write_reconciles_before_next_independent_job(pipeline, monkeypatch, committed_before_error):
    store, repository, _ = pipeline
    trace, failure_writes = [], []
    finished = Event()

    def fail_first_detection():
        if trace == ["detection"]:
            raise ValueError("Injected detection failure")

    worker, first_incident, first_id = enqueue(pipeline, fake_engines(trace, on_detect=fail_first_detection))
    _, second_incident, second_id = enqueue(pipeline)
    original_fail = repository.fail
    original_complete = repository.complete

    def fail(item, code, message):
        failure_writes.append(item)
        if len(failure_writes) == 1:
            if committed_before_error:
                original_fail(item, code, message)
            raise sqlite_error()
        original_fail(item, code, message)

    def complete(item, url):
        original_complete(item, url)
        assert repository.get(first_id).error_code == "detection_failed"
        finished.set()

    monkeypatch.setattr(repository, "fail", fail)
    monkeypatch.setattr(repository, "complete", complete)
    wait_for_completion(worker, finished)
    assert failure_writes == [first_id] * (1 if committed_before_error else 2)
    assert trace == ["detection", "detection", "forecast", "planner"]
    assert store.get(first_incident).forecast_id is None
    assert store.get(second_incident).forecast_id == second_id


def test_worker_shutdown_interrupts_recheck_delay(pipeline, monkeypatch):
    _, repository, _ = pipeline
    worker, _, forecast_id = enqueue(pipeline)
    sleeping = Event()
    original_wait = worker._stop.wait

    def claim():
        raise sqlite_error()

    def wait(delay):
        if delay == worker_module.DB_RECHECK_INTERVAL:
            sleeping.set()
        return original_wait(delay)

    monkeypatch.setattr(repository, "claim", claim)
    monkeypatch.setattr(worker._stop, "wait", wait)
    monkeypatch.setattr(worker_module, "DB_RETRY_DELAYS", ())
    monkeypatch.setattr(worker_module, "DB_RECHECK_INTERVAL", 60)
    worker.start()
    try:
        assert sleeping.wait(5)
    finally:
        worker.stop()
    assert repository.get(forecast_id).status == "pending"


def test_worker_fatal_error_logs_and_rejects_new_http_jobs(tmp_path, monkeypatch, caplog, check_openapi):
    stopped = Event()
    original_work = ForecastOrchestrator._work

    def fatal_claim(self):
        raise sqlite_error(sqlite3.SQLITE_CORRUPT)

    def signal_worker_exit(self):
        try:
            original_work(self)
        finally:
            stopped.set()

    monkeypatch.setattr(ForecastRepository, "claim", fatal_claim)
    monkeypatch.setattr(ForecastOrchestrator, "_work", signal_worker_exit)
    private = tmp_path / "private"
    with TestClient(create_app(private, artifacts=tmp_path / "public")) as client:
        assert stopped.wait(5)
        assert "unrecoverable error" in caplog.text
        assert client.get("/api/health").json() == {"status": "ok"}
        response = client.post(f"/api/incidents/{incident(client)}/forecasts", json=catalog_request())
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "forecast_worker_unavailable"
        check_openapi(client, response, "/api/incidents/{incident_id}/forecasts", "startForecast")
    with closing(sqlite3.connect(private / "incidents.sqlite3")) as database:
        assert database.execute("SELECT count(*) FROM forecasts").fetchone() == (0,)


def complete_history(pipeline):
    _, repository, publisher = pipeline
    worker, incident_id, a = enqueue(pipeline, fake_engines([]))
    assert worker.run_next()
    _, _, b = enqueue(pipeline, incident_id=incident_id)
    assert worker.run_next()
    _, _, c = enqueue(pipeline, incident_id=incident_id)
    assert worker.run_next()
    history = [repository.get(item) for item in (a, b, c)]
    manifests = [publisher.root / "forecasts" / item / "manifest.json" for item in (a, b, c)]
    return worker, incident_id, history, manifests


@pytest.mark.parametrize("phase", ["runtime", "startup"])
@pytest.mark.parametrize("has_valid_predecessor", [True, False])
def test_fallback_checks_each_candidate_and_records_damage(pipeline, monkeypatch, phase, has_valid_predecessor):
    store, repository, publisher = pipeline
    worker, incident_id, history, manifests = complete_history(pipeline)
    a, b, c = [job.forecast_id for job in history]
    original_a = manifests[0].read_bytes()
    for manifest in (manifests[1:] if has_valid_predecessor else manifests):
        manifest.write_text("damaged", encoding="utf-8")

    checks = []
    original_verified = publisher.verified

    def verified(item, receipt):
        checks.append(item)
        return original_verified(item, receipt)

    monkeypatch.setattr(publisher, "verified", verified)
    if phase == "startup":
        worker.recover()
    else:
        assert worker.status(c).error.code == "artifact_integrity_error"
        assert checks == [c, b, a]

    active = store.get(incident_id)
    assert (active.status, active.forecast_id) == (("active", a) if has_valid_predecessor else ("created", None))
    for before in history:
        current = repository.get(before.forecast_id)
        if before.forecast_id == a and has_valid_predecessor:
            assert not current.integrity_failed_at
            assert manifests[0].read_bytes() == original_a
        else:
            assert worker.status(before.forecast_id).error.code == "artifact_integrity_error"
            assert current.integrity_failed_at
        assert replace(current, integrity_failed_at=None) == before
    assert {file.read_text(encoding="utf-8") for file in publisher.root.glob(".quarantine/*/manifest.json")} == {"damaged"}
    assert {item for item in checks} == {a, b, c}


def test_runtime_fallback_cannot_overwrite_newly_completed_forecast(pipeline, monkeypatch):
    store, repository, publisher = pipeline
    worker, incident_id, history, manifests = complete_history(pipeline)
    _, b, c = [job.forecast_id for job in history]
    manifests[2].write_text("damaged", encoding="utf-8")
    checking_fallback, newer_active = Event(), Event()
    original_verified = publisher.verified

    def pause_candidate_verification(item, receipt):
        if item == b:
            checking_fallback.set()
            assert newer_active.wait(5)
        return original_verified(item, receipt)

    monkeypatch.setattr(publisher, "verified", pause_candidate_verification)
    command = StartForecast.model_validate(catalog_request())
    newest = worker.enqueue(incident_id, load_demo(), command)
    with ThreadPoolExecutor(max_workers=1) as executor:
        lookup = executor.submit(worker.status, c)
        try:
            assert checking_fallback.wait(5)
            assert worker.run_next()
            assert store.get(incident_id).forecast_id == newest.forecast_id
        finally:
            newer_active.set()
        assert lookup.result(5).error.code == "artifact_integrity_error"

    assert repository.get(c).integrity_failed_at
    assert store.get(incident_id).forecast_id == newest.forecast_id
    assert worker.status(newest.forecast_id).status == "completed"
