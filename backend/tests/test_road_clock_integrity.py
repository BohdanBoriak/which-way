import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from functools import partial

import pytest
from fastapi.testclient import TestClient

from app.engines.contracts import Engines, RoadClockEdge, SpreadRates
from app.engines.detection import detect
from app.engines.forecast import ForecastParameters, forecast
from app.engines.road_clock import plan
from app.forecasts.models import StartForecast
from app.forecasts.orchestrator import ForecastOrchestrator
from app.forecasts.publisher import ForecastPublisher
from app.forecasts.repository import ForecastRepository, _road_clock_digest
from app.main import create_app
from app.scenarios import ScenarioDefinition, load_demo
from test_forecast_engine import observed_scene, point
from test_forecast_inputs import catalog_request, incident
from test_road_clock_integration import submit, terminal


@pytest.fixture
def stored(tmp_path, terminal):
    storage, public = tmp_path / "private", tmp_path / "public"
    repository = ForecastRepository(storage / "incidents.sqlite3")
    with TestClient(create_app(storage, artifacts=public)) as client:
        result = submit(client, incident(client), terminal).json()
    assert result["status"] == "completed", result
    return repository, result["forecast_id"]


@pytest.mark.parametrize(("field", "value"), [
    ("lower_bound_s", -1), ("lower_bound_s", float("nan")), ("upper_bound_s", float("inf")),
    ("upper_bound_s", 1), ("upper_bound_s", 3601), ("seconds_to_hazard", 999),
    ("seconds_to_hazard", "2301"), ("hazard_arrival_time", "2026-11-27T12:00:00Z"),
    ("availability_status", "already_affected"), ("availability_status", "not_affected_within_horizon"),
    ("availability_status", "unknown"), ("reason", "burned_area_restriction"), ("burned_area_restricted", True),
])
def test_r16_rejects_invalid_edge_evidence_before_routing(stored, field, value):
    repository, forecast_id = stored

    def change(data):
        edge = next(edge for edge in data["edges"] if edge["availability_status"] == "predicted_affected")
        edge[field] = value

    replace_and_reseal(repository, forecast_id, change)
    assert repository.load_road_clock(forecast_id) is None


@pytest.mark.parametrize("change", [
    pytest.param(lambda data: data["edges"].reverse(), id="reversed-directed-order"),
    pytest.param(lambda data: data["edges"].pop(), id="missing-directed-edge"),
    pytest.param(lambda data: data["edges"].append(data["edges"][0]), id="duplicate-directed-edge"),
    pytest.param(lambda data: data.update(horizon_s=1800), id="horizon"),
    pytest.param(lambda data: data.update(model="unsupported"), id="forecast-model"),
    pytest.param(lambda data: data.update(model="M0"), id="m0-cannot-use-m1-horizon-certificate"),
    pytest.param(lambda data: data.update(reference_time="2026-11-27T12:15:00Z"), id="reference-clock"),
    pytest.param(lambda data: data["metadata"].update(algorithm_version="other"), id="algorithm"),
    pytest.param(lambda data: data["metadata"].update(buffer_sides=8), id="buffer-sides"),
    pytest.param(lambda data: data["metadata"].update(exposure_buffer_m=1001), id="radius"),
    pytest.param(lambda data: data["metadata"].update(time_tolerance_s=0), id="tolerance"),
    pytest.param(lambda data: data["metadata"].update(source_ids=[]), id="source-lineage"),
    pytest.param(lambda data: data["metadata"]["initialization"].update(
        eligible_for_operational_decisions=True), id="operational-eligibility"),
    pytest.param(lambda data: data["metadata"]["initialization"].pop(
        "eligible_for_operational_decisions"), id="missing-eligibility-evidence"),
    pytest.param(lambda data: data["metadata"]["initialization"].update(
        pre_reference_evolution_resolved=True), id="pre-reference-evolution"),
    pytest.param(lambda data: data["metadata"]["initialization"].update(
        kind="experimental_historical_initialization"), id="initialization-kind"),
    pytest.param(lambda data: data["metadata"]["initialization"]["seed_timings"][0].update(
        observation_age_s=0), id="seed-timing"),
])
def test_r16_rejects_invalid_private_context_even_with_matching_digest(stored, change):
    repository, forecast_id = stored
    replace_and_reseal(repository, forecast_id, change)
    assert repository.load_road_clock(forecast_id) is None


def replace_and_reseal(repository, forecast_id, change):
    # Exercise semantic validation even when the checksum gate accepts the bytes.
    with closing(sqlite3.connect(repository.database)) as connection, connection:
        snapshot, request, old_result = connection.execute(
            "SELECT snapshot_json, request_json, result_json FROM forecasts JOIN forecast_road_clock USING (forecast_id)"
            " WHERE forecast_id = ?", (forecast_id,),
        ).fetchone()
        data = json.loads(old_result)
        change(data)
        result = json.dumps(data)
        connection.execute("UPDATE forecast_road_clock SET result_json = ? WHERE forecast_id = ?", (result, forecast_id))
        connection.execute(
            "UPDATE forecasts SET road_clock_sha256 = ? WHERE forecast_id = ?",
            (_road_clock_digest(forecast_id, snapshot, request, result), forecast_id),
        )


@pytest.mark.parametrize("damage", ["missing", "malformed", "snapshot"])
def test_r16_recovery_rejects_damage_and_restores_previous_active_forecast(tmp_path, terminal, damage):
    storage, public = tmp_path / "private", tmp_path / "public"
    repository = ForecastRepository(storage / "incidents.sqlite3")
    with TestClient(create_app(storage, artifacts=public)) as client:
        incident_id = incident(client)
        first, second = (submit(client, incident_id, terminal).json() for _ in range(2))
        assert first["status"] == second["status"] == "completed"
        fallback, damaged = first["forecast_id"], second["forecast_id"]
        original = repository.load_road_clock(fallback)
        assert original is not None
    assert (public / "forecasts" / damaged / "manifest.json").exists()
    with closing(sqlite3.connect(repository.database)) as connection, connection:
        if damage == "missing":
            connection.execute("DELETE FROM forecast_road_clock WHERE forecast_id = ?", (damaged,))
        elif damage == "malformed":
            connection.execute("UPDATE forecast_road_clock SET result_json = '{' WHERE forecast_id = ?", (damaged,))
        else:
            changed = json.loads(repository.get(damaged).snapshot_json)
            changed["inputs"]["road_network"]["edges"][0]["speed_m_s"] += 1
            connection.execute("UPDATE forecasts SET snapshot_json = ? WHERE forecast_id = ?", (json.dumps(changed), damaged))
    assert repository.load_road_clock(damaged) is None

    with TestClient(create_app(storage, artifacts=public, engines=Engines())) as restarted:
        failed = restarted.get(f"/api/forecasts/{damaged}").json()
        assert failed["status"] == "failed" and failed["error"]["code"] == "artifact_integrity_error"
        assert restarted.get(f"/api/incidents/{incident_id}").json()["forecast_id"] == fallback
        assert ForecastRepository(repository.database).load_road_clock(fallback) == original
        assert repository.load_road_clock(damaged) is None
    assert not (public / "forecasts" / damaged).exists()
    assert any(path.is_dir() for path in (public / ".quarantine").glob(f"{damaged}_*"))


def test_r16_unsealed_legacy_forecast_remains_viewable_only(tmp_path, terminal):
    storage, public = tmp_path / "private", tmp_path / "public"
    repository = ForecastRepository(storage / "incidents.sqlite3")
    with TestClient(create_app(storage, artifacts=public)) as client:
        result = submit(client, incident(client), terminal).json()
        assert result["status"] == "completed"
    forecast_id = result["forecast_id"]
    with closing(sqlite3.connect(repository.database)) as connection, connection:
        connection.execute("DELETE FROM forecast_road_clock WHERE forecast_id = ?", (forecast_id,))
        connection.execute("ALTER TABLE forecasts DROP COLUMN road_clock_sha256")
    with TestClient(create_app(storage, artifacts=public, engines=Engines())) as restarted:
        assert restarted.get(f"/api/forecasts/{forecast_id}").json()["status"] == "completed"
        assert repository.load_road_clock(forecast_id) is None


@pytest.mark.parametrize("lost_record", [False, True])
def test_r16_restart_reconciles_running_publication_with_private_record(tmp_path, lost_record):
    storage, public = tmp_path / "private", tmp_path / "public"
    repository = ForecastRepository(storage / "incidents.sqlite3")
    with TestClient(create_app(storage, artifacts=public)) as client:
        incident_id = incident(client)

    worker = ForecastOrchestrator(repository, ForecastPublisher(public), Engines(detect, forecast, plan))
    request = StartForecast.model_validate({**catalog_request(), "forecast_horizon_s": 3600})
    forecast_id = worker.enqueue(incident_id, load_demo(), request).forecast_id
    job = repository.claim()
    assert worker._execute(job) is None
    assert repository.get(forecast_id).stage == "publication"
    assert repository.load_road_clock(forecast_id) is None

    if lost_record:
        with closing(sqlite3.connect(repository.database)) as connection, connection:
            connection.execute("DELETE FROM forecast_road_clock WHERE forecast_id = ?", (forecast_id,))
    with TestClient(create_app(storage, artifacts=public, engines=Engines())) as restarted:
        forecast_state = restarted.get(f"/api/forecasts/{forecast_id}").json()
        active = restarted.get(f"/api/incidents/{incident_id}").json()
        if lost_record:
            assert forecast_state["status"] == "failed" and forecast_state["error"]["code"] == "job_interrupted"
            assert active["forecast_id"] is None and repository.load_road_clock(forecast_id) is None
        else:
            assert forecast_state["status"] == "completed" and active["forecast_id"] == forecast_id
            assert repository.load_road_clock(forecast_id).graph == load_demo().inputs.road_network


@pytest.mark.parametrize("mutation", ["stamp", "nonfinite", "burned", "source", None])
def test_r16_repository_checks_engine_output_before_publication(tmp_path, terminal, monkeypatch, mutation):
    storage, public = tmp_path / "private", tmp_path / "public"
    repository = ForecastRepository(storage / "incidents.sqlite3")
    polygon = {"type": "Polygon", "coordinates": [[
        [24.008, 49.009], [24.013, 49.009], [24.013, 49.014], [24.008, 49.014], [24.008, 49.009],
    ]]}
    scenario = observed_scene(point(24.018, 49.026), polygon).model_dump(mode="json")
    inputs = scenario["inputs"]
    inputs["sources"].append({**inputs["sources"][0], "source_id": "burned_fixture"})
    inputs["observations"][1].update({
        "observation_id": "burned_fixture", "observation_type": "burned_area", "source_id": "burned_fixture",
    })
    scenario = ScenarioDefinition.model_validate(scenario)
    monkeypatch.setattr("app.main.load_scenarios", lambda _: {scenario.inputs.scenario_id: scenario})

    def checked_plan(*args):
        result = plan(*args)
        edges = list(result.road_clock)
        blocked = next(index for index, edge in enumerate(edges) if edge.burned_area_restricted)
        if mutation == "stamp":
            edges[blocked] = RoadClockEdge(
                edges[blocked].edge_id, "already_affected", args[3].reference_time + timedelta(seconds=1), 0, 0, 0,
            )
        elif mutation == "nonfinite":
            edges[blocked] = replace(edges[blocked], lower_bound_s=float("nan"))
        elif mutation == "burned":
            # A coherent public after-horizon state must still be rejected on a burned edge.
            edges[blocked] = RoadClockEdge(edges[blocked].edge_id, "not_affected_within_horizon", None, None, 3600)
        elif mutation == "source":
            metadata = result.road_clock_metadata
            return replace(result, road_clock_metadata=replace(
                metadata, source_ids=tuple(source for source in metadata.source_ids if source != "test_wind"),
            ))
        return replace(result, road_clock=tuple(edges))

    observed_forecast = partial(forecast, parameters=ForecastParameters(directional_rates=SpreadRates(2, 1, 1.5)))
    with TestClient(create_app(storage, artifacts=public, engines=Engines(detect, observed_forecast, checked_plan))) as client:
        incident_id = incident(client)
        result = submit(client, incident_id, terminal).json()
        if mutation is None:
            assert result["status"] == "completed", result
            clock = repository.load_road_clock(result["forecast_id"])
            assert any(edge.burned_area_restricted and edge.availability_status == "unknown" for edge in clock.edges)
            assert clock.metadata.initialization.kind == "experimental_historical_initialization"
            assert not clock.metadata.initialization.eligible_for_operational_decisions
            assert "burned_fixture" in clock.metadata.source_ids

            def remove_burned_restriction(data):
                edge = next(edge for edge in data["edges"] if edge["burned_area_restricted"])
                edge.update(
                    availability_status="not_affected_within_horizon", lower_bound_s=3600,
                    reason=None, burned_area_restricted=False,
                )

            replace_and_reseal(repository, result["forecast_id"], remove_burned_restriction)
            assert repository.load_road_clock(result["forecast_id"]) is None
        else:
            assert result["status"] == "failed" and result["error"]["code"] == "planner_failed"
            assert client.get(f"/api/incidents/{incident_id}").json()["forecast_id"] is None
            assert not (public / "forecasts" / result["forecast_id"]).exists()
            with closing(sqlite3.connect(repository.database)) as connection:
                assert connection.execute("SELECT count(*) FROM forecast_road_clock").fetchone() == (0,)


def test_r16_verified_road_clock_is_validated_once_per_sealed_record(stored, monkeypatch):
    # Every route request loads the Road Clock; re-validating unchanged sealed bytes (burned-area geometry for every
    # edge) took seconds per request on EMSR435. The same sealed record is served from memory, unchanged.
    import app.forecasts.repository as repository_module

    repository, forecast_id = stored
    calls = []
    original = repository_module.validate_record
    monkeypatch.setattr(repository_module, "validate_record", lambda *args: calls.append(1) or original(*args))
    first = repository.load_road_clock(forecast_id)
    second = repository.load_road_clock(forecast_id)
    assert first is not None and second == first and len(calls) == 1
    assert ForecastRepository(repository.database).load_road_clock(forecast_id) == first  # own cache: validates
    assert len(calls) == 2

    # The quarantine flag and the seal still gate a cached record.
    with closing(sqlite3.connect(repository.database)) as connection, connection:
        connection.execute("UPDATE forecasts SET integrity_failed_at = '2026-11-29T00:00:00Z' WHERE forecast_id = ?", (forecast_id,))
    assert repository.load_road_clock(forecast_id) is None
    with closing(sqlite3.connect(repository.database)) as connection, connection:
        connection.execute("UPDATE forecasts SET integrity_failed_at = NULL WHERE forecast_id = ?", (forecast_id,))
    assert repository.load_road_clock(forecast_id) == first and len(calls) == 2
    with closing(sqlite3.connect(repository.database)) as connection, connection:
        connection.execute("UPDATE forecast_road_clock SET result_json = result_json || ' ' WHERE forecast_id = ?", (forecast_id,))
    assert repository.load_road_clock(forecast_id) is None
    # A resealed (changed) record is a different sealed record and is validated again.
    replace_and_reseal(repository, forecast_id, lambda data: data["metadata"].update(buffer_sides=8))
    assert repository.load_road_clock(forecast_id) is None
    assert len(calls) == 3
