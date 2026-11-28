import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from functools import partial
from threading import Event

import numpy as np
import pytest
from fastapi.testclient import TestClient
from shapely import get_parts, is_ccw, transform
from shapely.geometry import Point as MetricPoint
from shapely.geometry import box, shape

from app import main
from app.engines.contracts import Engines, ForecastConfig, ModeledArrival, SpreadRates
from app.engines.detection import detect
from app.engines.forecast import (
    ForecastParameters, InsufficientInitializationEvidence, InvalidForecastInputs, InvalidSpreadParameters, InvalidWindCoverage,
    UnconfiguredSpreadRates, forecast,
)
from app.engines.forecast_spatial import ForecastResourceLimit, MetricDomain
from app.forecasts.repository import ForecastRepository
from app.geodata.models import HazardInputs, Point, Polygon
from app.scenarios import ScenarioDefinition, load_demo
from test_detection_publication import plan_stub
from test_forecast_inputs import catalog_request, incident


def observed_scene(*geometries, wind_provenance="observed"):
    payload = load_demo().model_dump()
    inputs = payload["inputs"]
    inputs["scenario_type"] = "historical"
    source = inputs["sources"][0]
    source.update(provenance="observed", availability_evidence="Test-only availability record")
    inputs["sources"] = (*inputs["sources"], {
        **source, "source_id": "test_wind", "name": "Test-only wind", "provenance": wind_provenance,
        "limitations": ("Held uniform in the example.",),
    })
    inputs["wind"]["source_id"] = "test_wind"
    seed = inputs["observations"][0]
    inputs["observations"] = tuple({
        **seed, "observation_id": seed["observation_id"] if index == 0 else f"seed_{index}",
        "provenance": "observed", "observation_type": "active_fire", "geometry": geometry,
    } for index, geometry in enumerate(geometries))
    payload["evacuation_points"] = ()
    return ScenarioDefinition.model_validate(payload)


def point(lon, lat):
    return Point(type="Point", coordinates=(lon, lat))


def model(inputs, parameters=ForecastParameters(), horizon=900, step=300):
    t0 = inputs.forecast_reference_time
    initial = detect(inputs, inputs.observations[0], t0)
    return forecast(initial, inputs, ForecastConfig(t0, horizon, step), parameters=parameters)


def wind_coverage(inputs, coverage):
    sources = tuple(
        source.model_copy(update={"coverage": coverage}) if source.source_id == inputs.wind.source_id else source
        for source in inputs.sources
    )
    return inputs.model_copy(update={"sources": sources})


@pytest.mark.parametrize("bounds", [(23.9, 48.9, 24.1, 49.1), (24.0, 49.0, 24.04, 49.04)],
                         ids=["larger-than-scenario", "exact-scenario"])
def test_r14_m1_accepts_full_or_identical_wind_bounds(bounds):
    inputs = wind_coverage(observed_scene(point(24.018, 49.026)).inputs, bounds)
    result = model(inputs, ForecastParameters(directional_rates=SpreadRates(2, 1, 1.5)))
    assert result.bounds == inputs.bounds
    assert result.metadata.source_ids == ("source_demo_01", "test_wind")


@pytest.mark.parametrize("bounds", [(24.0, 49.0, 24.02, 49.04), (25, 49, 26, 50)], ids=["partial", "disjoint"])
def test_r14_m1_rejects_insufficient_wind_coverage(bounds):
    inputs = wind_coverage(observed_scene(point(24.018, 49.026)).inputs, bounds)
    with pytest.raises(InvalidWindCoverage) as failure:
        model(inputs, ForecastParameters(directional_rates=SpreadRates(2, 1, 1.5)))
    assert failure.value.code == "invalid_wind_coverage"


@pytest.mark.parametrize("bounds", [
    None, (24, 49, 24), (24.04, 49, 24, 49.04), (24, 49, 24.04, float("inf")), (24, 49, 24.04, 91),
], ids=["missing", "incomplete", "reversed", "nonfinite", "geographic-range"])
def test_r14_m1_rejects_invalid_direct_wind_bounds(bounds):
    inputs = wind_coverage(observed_scene(point(24.018, 49.026)).inputs, bounds)
    with pytest.raises(InvalidWindCoverage):
        model(inputs, ForecastParameters(directional_rates=SpreadRates(2, 1, 1.5)))


def test_r14_m0_is_independent_of_wind_coverage():
    inputs = observed_scene(point(24.018, 49.026)).inputs
    parameters = ForecastParameters(model="M0", base_rate_m_s=1)
    full = model(inputs, parameters)
    partial = model(wind_coverage(inputs, (24.0, 49.0, 24.02, 49.04)), parameters)
    assert full.frames == partial.frames
    assert full.metadata == partial.metadata
    assert "test_wind" not in partial.metadata.source_ids


def test_f11_calm_wind_matches_m0_and_positive_wind_rate_basis_is_explicit():
    inputs = load_demo().inputs
    payload = inputs.model_dump()
    payload["wind"]["wind_speed_m_s"] = 0
    calm = HazardInputs.model_validate(payload)
    iso, ellipse = model(calm, ForecastParameters("M0")), model(calm)
    assert iso.metadata.rates == ellipse.metadata.rates == SpreadRates(0.5, 0.5, 0.5)
    assert iso.frames == ellipse.frames
    assert ellipse.metadata.wind_speed_m_s == 0
    experiment = model(inputs)
    assert experiment.metadata.rates == SpreadRates(0.875, 2 / 7, 0.5)
    assert experiment.metadata.rate_basis == "synthetic_wind_experiment"


def test_f18_f19_projected_geographic_bounds_and_distinct_declared_coverage():
    inputs = load_demo().inputs
    result = model(inputs)
    domain = MetricDomain(inputs.metric_crs, inputs.bounds)
    corner = domain.forward.transform(inputs.bounds[0], inputs.bounds[1])
    outside = domain.forward.transform(inputs.bounds[0] - 0.0001, inputs.bounds[1] + 0.01)
    assert result.arrival_field.sample(*corner) == "no_arrival_within_horizon"
    assert result.arrival_field.sample(*outside) == "insufficient_data"
    assert result.bounds == inputs.bounds
    assert result.metadata.coverage_ring_m == tuple(domain.coverage.exterior.coords)
    assert abs(result.metadata.coverage_ring_m[0][0]) > 1e5


def test_f21_f22_initialization_metadata_records_ages_and_observed_rates_are_opt_in():
    inputs = load_demo().inputs
    result = model(inputs)
    timing, = result.metadata.initialization.seed_timings
    assert (timing.observation_age_s, timing.availability_latency_s, timing.availability_lag_s) == (900, 300, 600)
    assert result.metadata.initialization.kind == "synthetic_demonstration"
    assert not result.metadata.initialization.pre_reference_evolution_resolved
    historical = observed_scene(point(24.018, 49.026)).inputs
    with pytest.raises(UnconfiguredSpreadRates):
        model(historical)
    experiment = model(historical, ForecastParameters(directional_rates=SpreadRates(2, 1, 1.5)))
    assert experiment.metadata.initialization.kind == "experimental_historical_initialization"
    assert not experiment.metadata.initialization.eligible_for_operational_decisions
    assert experiment.metadata.initialization.seed_timings == (timing,)
    assert "[test_wind] Held uniform in the example." in experiment.limitations
    assert experiment.provenance == "modeled"


def test_f21_rejects_missing_or_future_seed_timing_in_direct_call():
    inputs = load_demo().inputs
    t0 = inputs.forecast_reference_time
    initial = detect(inputs, inputs.observations[0], t0)
    bad_seed = inputs.observations[0].model_copy(update={"received_at": t0 + timedelta(seconds=1)})
    with pytest.raises(InsufficientInitializationEvidence) as error:
        forecast(initial, inputs.model_copy(update={"observations": (bad_seed,)}), ForecastConfig(t0, 900, 300))
    assert error.value.initialization.kind == "insufficient_initialization_evidence"
    with pytest.raises(InsufficientInitializationEvidence):
        forecast(replace(initial, observation_timings=()), inputs, ForecastConfig(t0, 900, 300))


@pytest.mark.parametrize(("horizon", "step"), [(0, 5), (5, 0), (18, 4), (90_000, 300), (500, 1)])
def test_f25_invalid_horizon_and_step(horizon, step):
    with pytest.raises(InvalidForecastInputs):
        model(load_demo().inputs, horizon=horizon, step=step)


def test_f24_rejects_nonfinite_wind_or_cell_size():
    inputs = load_demo().inputs
    invalid = inputs.model_copy(update={"wind": inputs.wind.model_copy(update={"wind_speed_m_s": float("inf")})})
    with pytest.raises(InvalidForecastInputs):
        model(invalid)
    with pytest.raises(InvalidSpreadParameters):
        model(inputs, ForecastParameters(frame_cell_size_m=float("nan")))


def test_f26_f38_repeat_execution_is_deterministic_and_immutably_preserves_inputs():
    inputs = load_demo().inputs
    before = inputs.model_dump()
    one, two = model(inputs), model(inputs)
    assert one.frames == two.frames and one.metadata == two.metadata
    x, y = MetricDomain(inputs.metric_crs, inputs.bounds).forward.transform(24.02, 49.025)
    assert one.arrival_field.sample(x, y) == two.arrival_field.sample(x, y)
    assert inputs.model_dump() == before


def test_f27_f28_f29_f31_f33_frames_follow_grid_centers_and_clip_to_bounds():
    inputs = load_demo().inputs
    result = model(inputs, ForecastParameters("M0", base_rate_m_s=1.0, frame_cell_size_m=80))
    domain = MetricDomain(result.metric_crs, result.bounds)
    assert [frame.offset_s for frame in result.frames] == [0, 300, 600, 900]
    assert result.frames[0].geometry is None
    frames = [shape(frame.geometry.model_dump(mode="json")) for frame in result.frames if frame.geometry is not None]
    assert len(frames) == 3
    geographic_aoi = box(*inputs.bounds)
    for frame in frames:
        assert frame.is_valid and geographic_aoi.covers(frame)
    for earlier, later in zip(frames, frames[1:]):
        assert later.area > earlier.area and earlier.difference(later).area < 1e-13

    grid = result.metadata.frame_grid
    cells = np.array([(i, j) for i in range(10, 35, 3) for j in range(10, 35, 3)])
    x = grid.origin_m[0] + (cells[:, 0] + 0.5) * grid.cell_size_m
    y = grid.origin_m[1] + (cells[:, 1] + 0.5) * grid.cell_size_m
    t = result.arrival_field.arrival_seconds(x, y)
    lon, lat = domain.inverse.transform(x, y)
    assert t[np.isfinite(t)].min() < 600 < t[np.isfinite(t)].max()
    for time, xx, yy in zip(t, lon, lat):
        assert frames[1].covers(MetricPoint(xx, yy)) == (time <= 600)


def test_f30_seeds_remain_separate_then_merge_and_f17_hole_preserves_time_zero():
    inputs = observed_scene(point(24.013, 49.020), point(24.027, 49.020)).inputs
    config = ForecastParameters("M0", base_rate_m_s=1)
    result = model(inputs, config, horizon=900, step=150)
    early = shape(result.frames[1].geometry.model_dump(mode="json"))
    late = shape(result.frames[-1].geometry.model_dump(mode="json"))
    assert len(get_parts(early)) == 2
    assert late.geom_type == "Polygon"
    polygon = Polygon(type="Polygon", coordinates=(
        ((24.008, 49.008), (24.032, 49.008), (24.032, 49.032), (24.008, 49.032), (24.008, 49.008)),
        ((24.015, 49.015), (24.015, 49.025), (24.025, 49.025), (24.025, 49.015), (24.015, 49.015)),
    ))
    with_hole = model(observed_scene(polygon).inputs, config)
    frame = shape(with_hole.frames[0].geometry.model_dump(mode="json"))
    center = MetricPoint(24.02, 49.02)
    assert len(frame.interiors) == 1 and not frame.covers(center)
    domain = MetricDomain(inputs.metric_crs, inputs.bounds)
    arrival = with_hole.arrival_field.sample(*domain.forward.transform(center.x, center.y))
    assert isinstance(arrival, ModeledArrival) and arrival.offset_s > 0


def test_f37_resource_budget_rejects_fine_grid_without_changing_configuration():
    inputs = load_demo().inputs
    with pytest.raises(ForecastResourceLimit):
        model(inputs, ForecastParameters(frame_cell_size_m=1))
    with pytest.raises(ForecastResourceLimit):
        model(inputs, ForecastParameters(frame_cell_size_m=20), horizon=28_800, step=100)


@pytest.fixture
def terminal(monkeypatch):
    event = Event()

    def watch(write):
        def signal(self, *args):
            write(self, *args)
            event.set()
        return signal

    monkeypatch.setattr(ForecastRepository, "complete", watch(ForecastRepository.complete))
    monkeypatch.setattr(ForecastRepository, "fail", watch(ForecastRepository.fail))
    return event


def submit(client, terminal):
    incident_id = incident(client)
    accepted = client.post(f"/api/incidents/{incident_id}/forecasts", json=catalog_request())
    assert accepted.status_code == 202
    forecast_id = accepted.json()["forecast_id"]
    assert terminal.wait(8)
    response = client.get(f"/api/forecasts/{forecast_id}")
    assert response.status_code == 200
    return response


def test_f32_f34_real_engines_publish_geojson_with_correct_winding(tmp_path, terminal):
    observed = []

    def planner(result, roads, destinations, config):
        observed.append(result.metadata)
        return replace(plan_stub(result, roads, destinations, config), provenance="synthetic")

    public = tmp_path / "public"
    app = main.create_app(tmp_path / "private", artifacts=public, engines=Engines(detect, forecast, planner))
    with TestClient(app) as client:
        response = submit(client, terminal).json()
        assert response["status"] == "completed", response
    assert observed[0].initialization.kind == "synthetic_demonstration"
    assert not observed[0].initialization.eligible_for_operational_decisions
    with closing(sqlite3.connect(tmp_path / "private" / "incidents.sqlite3")) as connection:
        stored, = connection.execute(
            "SELECT metadata_json FROM forecast_science WHERE forecast_id = ?", (response["forecast_id"],),
        ).fetchone()
    scientific = json.loads(stored)
    assert scientific["metric_crs"] == "EPSG:32635"
    assert scientific["metadata"]["initialization"]["seed_timings"][0]["observation_age_s"] == 900
    assert scientific["metadata"]["rates"]["head_m_s"] == 0.875
    assert scientific["metadata"]["frame_grid"]["cell_size_m"] == 60
    root = public / "forecasts" / response["forecast_id"]
    hazard = json.loads((root / "hazard_forecast.geojson").read_bytes())
    assert [item["properties"]["offset_s"] for item in hazard["features"]] == [900, 1800]
    for feature in hazard["features"]:
        for polygon in get_parts(shape(feature["geometry"])):
            assert is_ccw(polygon.exterior)
            assert all(not is_ccw(ring) for ring in polygon.interiors)


@pytest.mark.parametrize(("failure", "error_code"), [
    ("resource", "forecast_resource_limit"), ("source", "forecast_source_provenance_unsupported"),
])
def test_f35_safe_typed_forecast_errors_and_manifest_provenance(failure, error_code, tmp_path, monkeypatch, terminal, check_openapi):
    public = tmp_path / "public"
    parameters = ForecastParameters(frame_cell_size_m=1)
    planner = plan_stub
    if failure == "source":
        scene = observed_scene(point(24.018, 49.026), wind_provenance="modeled")
        monkeypatch.setattr(main, "load_scenarios", lambda _: {scene.inputs.scenario_id: scene})
        parameters = ForecastParameters(directional_rates=SpreadRates(2, 1, 1.5))
    engines = Engines(detection=detect, forecast=partial(forecast, parameters=parameters), planner=planner)
    with TestClient(main.create_app(tmp_path / "private", artifacts=public, engines=engines)) as client:
        response = submit(client, terminal)
        assert response.json()["status"] == "failed"
        assert response.json()["error"]["code"] == error_code
        check_openapi(client, response, "/api/forecasts/{forecast_id}", "getForecast")
    assert not public.exists()


def test_f36_missing_planner_returns_engine_unavailable_without_artifacts(tmp_path, terminal):
    public = tmp_path / "public"
    with TestClient(main.create_app(tmp_path / "private", artifacts=public, engines=Engines(detect, forecast))) as client:
        response = submit(client, terminal).json()
        assert response["status"] == "failed" and response["error"]["code"] == "engine_unavailable"
    assert not public.exists()


def test_r14_invalid_wind_coverage_propagates_through_pipeline(tmp_path, monkeypatch, terminal, check_openapi):
    scene = observed_scene(point(24.018, 49.026))
    inputs = wind_coverage(scene.inputs, (24.0, 49.0, 24.02, 49.04))
    scene = scene.model_copy(update={"inputs": inputs})
    monkeypatch.setattr(main, "load_scenarios", lambda _: {scene.inputs.scenario_id: scene})
    parameters = ForecastParameters(directional_rates=SpreadRates(2, 1, 1.5))
    engines = Engines(detect, partial(forecast, parameters=parameters), plan_stub)
    public = tmp_path / "public"
    with TestClient(main.create_app(tmp_path / "private", artifacts=public, engines=engines)) as client:
        response = submit(client, terminal)
        assert response.json()["status"] == "failed"
        assert response.json()["error"] == {
            "code": "invalid_wind_coverage",
            "message": "Verified wind coverage is required for the entire forecast area.",
        }
        check_openapi(client, response, "/api/forecasts/{forecast_id}", "getForecast")
    assert not public.exists()
