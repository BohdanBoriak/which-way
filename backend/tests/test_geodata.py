import hashlib
import io
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.geodata import cache
from app.geodata.models import Bounds, HazardInputs, Point
from app.geodata.osm import edges_for_way
from app.geodata.prepare import prepare_demo
from app.scenarios import load_demo, load_hazard_inputs, load_scenarios


@pytest.mark.parametrize(
    "bounds",
    [[30, 51, 20, 52], [20, 52, 30, 51], [-181, 10, 30, 51], [20, 10, 30, 91]],
)
def test_invalid_bounds(bounds: list[float]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(Bounds).validate_python(bounds)


def test_point_bounds_and_dimensions() -> None:
    assert Point(type="Point", coordinates=(30.2, 51.4)).coordinates == (30.2, 51.4)
    for coordinates in ((30.2, 95), (190, 51.4), (30.2, 51.4, 5)):
        with pytest.raises(ValidationError):
            Point.model_validate({"type": "Point", "coordinates": coordinates})


def test_prepared_demo(tmp_path: Path) -> None:
    output = prepare_demo(tmp_path)
    assert output.is_file()
    inputs = load_hazard_inputs("scenario_demo_01", tmp_path)
    assert inputs.metric_crs == "EPSG:32635"
    assert inputs.wind.wind_from_deg == 270
    assert inputs.observations[0].observation_type == "synthetic_ignition"
    assert len(inputs.road_network.edges) == 3


def test_incomplete_observed_data_is_not_replaced(tmp_path: Path) -> None:
    prepared = tmp_path / "prepared" / "emsr435"
    prepared.mkdir(parents=True)
    (prepared / "scenario.json").write_text('{"inputs":{"scenario_id":"emsr435"}}', encoding="utf-8")
    scenarios = load_scenarios(tmp_path)
    assert list(scenarios) == ["scenario_demo_01", "scenario_emsr435"]
    assert scenarios["scenario_emsr435"].inputs.scenario_type == "historical"
    with pytest.raises(FileNotFoundError, match="emsr435"):
        load_hazard_inputs("emsr435", tmp_path)


def test_cutoff_rejects_unknown_or_late_availability() -> None:
    demo = load_demo().inputs
    latest = demo.forecast_reference_time + timedelta(seconds=1)
    for received in (None, latest):
        data = demo.model_dump()
        data["observations"][0]["received_at"] = received
        with pytest.raises(ValidationError, match="at the cutoff"):
            HazardInputs.model_validate(data)
        data = demo.model_dump()
        data["sources"][0]["available_at"] = received
        with pytest.raises(ValidationError, match="at the cutoff"):
            HazardInputs.model_validate(data)


def test_real_scenario_rejects_synthetic_inputs() -> None:
    data = load_demo().inputs.model_dump()
    data["scenario_type"] = "historical"
    with pytest.raises(ValidationError, match="cannot use synthetic inputs"):
        HazardInputs.model_validate(data)


def test_missing_network_and_observation_outside_aoi() -> None:
    data = load_demo().inputs.model_dump()
    data["observations"][0]["geometry"]["coordinates"] = (60, 70)
    with pytest.raises(ValidationError, match="outside the scenario bounds"):
        HazardInputs.model_validate(data)
    data = load_demo().inputs.model_dump()
    del data["road_network"]
    with pytest.raises(ValidationError, match="road_network"):
        HazardInputs.model_validate(data)


def test_directed_roads_and_maxspeed() -> None:
    nodes = {1: (0, 0), 2: (0, 0.01), 3: (0, 0.02)}

    def project(x: float, y: float) -> tuple[float, float]:
        return (x * 10_000, y * 10_000)

    reverse = edges_for_way(5, [1, 2, 3], nodes, {"highway": "primary", "oneway": "-1", "maxspeed": "18"}, project)
    assert [road.from_node_id for road in reverse] == ["osm_2", "osm_3"]
    assert [road.to_node_id for road in reverse] == ["osm_1", "osm_2"]
    assert reverse[0].length_m == 100
    assert reverse[0].speed_m_s == 5
    assert reverse[0].travel_time_s == 20
    assert reverse[0].speed_basis == "osm_maxspeed"
    denied = edges_for_way(5, [1, 2], nodes, {"highway": "primary", "motor_vehicle": "private"}, project)
    assert denied == []
    both = edges_for_way(5, [1, 2], nodes, {"highway": "residential"}, project)
    assert [edge.to_node_id for edge in both] == ["osm_2", "osm_1"]


def test_verified_download_is_reused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"test payload"
    calls = []

    def open_source(request, timeout):
        calls.append(request.full_url)
        return io.BytesIO(payload)

    monkeypatch.setattr(cache, "urlopen", open_source)
    path = tmp_path / "raw" / "example"
    url = "https://example.invalid/test"
    digest = hashlib.sha256(payload).hexdigest()
    first = cache.fetch(url, path, size=len(payload), sha256=digest)
    assert first == cache.fetch(url, path, size=len(payload), sha256=digest)
    assert calls == [url]
    assert path.read_bytes() == payload
    with pytest.raises(ValueError, match="verification"):
        cache.fetch(url, tmp_path / "invalid", size=len(payload), sha256="a" * 64)
    assert not (tmp_path / "invalid").exists()
