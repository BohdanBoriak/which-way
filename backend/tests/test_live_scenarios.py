"""Current scenarios built on demand from a live FIRMS detection, with injected fetchers (no network)."""

import json
import time
from datetime import UTC, datetime, timedelta
from urllib.error import URLError

import pytest
from fastapi.testclient import TestClient

from app import live_fires, live_scenarios
from app.engines.destinations import eligible_destination, unique_nodes
from app.live_fires import Hotspot, SourceSnapshot
from app.live_scenarios import LiveScenarioBuilder, LiveScenarioError
from app.main import create_app
from app.routes import route_warnings
from app.scenarios import load_scenarios


LON, LAT = 30.512345, 50.432109  # synthetic test position with distinctive digits
STEP = 0.01


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tests must not perform network I/O")
    monkeypatch.setattr(live_fires, "urlopen", refuse)
    monkeypatch.setattr(live_scenarios, "urlopen", refuse)
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "1")


def now():
    return datetime.now(UTC)


def hotspots(age=timedelta(hours=2), confidence="nominal"):
    observed = (now() - age).replace(second=0, microsecond=0)
    return tuple(
        Hotspot("firms_viirs_noaa20_nrt", LON + dx, LAT + dy, observed, confidence, 12.5)
        for dx, dy in ((0.0, 0.0), (0.003, 0.001), (-0.002, 0.002))
    )


def snapshot(spots=None, state="current"):
    retrieved = now() - timedelta(minutes=5)
    return SourceSnapshot(
        "firms_viirs_noaa20_nrt", "Test source", state, retrieved - timedelta(minutes=20), retrieved,
        hotspots() if spots is None else spots,
    )


class FakeProvider:
    def __init__(self, *snapshots):
        self.value = snapshots or (snapshot(),)

    def snapshots(self):
        return self.value


def overpass_grid(footways: bool = False) -> bytes:
    """A synthetic road grid (tertiary roads every STEP degrees) and three named synthetic places.

    footways adds a footway along each grid diagonal of the inner area and a forest path between two diagonals.
    """
    elements, ids = [], {}
    span = range(-9, 10)
    for i in span:
        for j in span:
            ids[i, j] = 1000 + len(ids)
            elements.append({"type": "node", "id": ids[i, j], "lat": round(LAT + j * STEP, 7), "lon": round(LON + i * STEP * 1.5, 7)})
    way = 1
    for j in span:
        elements.append({"type": "way", "id": way, "nodes": [ids[i, j] for i in span], "tags": {"highway": "tertiary"}})
        way += 1
    for i in span:
        elements.append({"type": "way", "id": way, "nodes": [ids[i, j] for j in span], "tags": {"highway": "tertiary"}})
        way += 1
    if footways:
        for k in range(-6, 6):
            elements.append({"type": "way", "id": 5000 + k, "nodes": [ids[k, k], ids[k + 1, k + 1]], "tags": {"highway": "footway"}})
            elements.append({"type": "way", "id": 6000 + k, "nodes": [ids[k, -k], ids[k + 1, -k - 1]], "tags": {"highway": "path"}})
    for number, (i, j, kind) in enumerate(((6, 6, "town"), (-6, -5, "village"), (6, -6, "village"))):
        elements.append({
            "type": "node", "id": 900 + number, "lat": LAT + j * STEP + 0.0004, "lon": LON + i * STEP * 1.5 + 0.0004,
            "tags": {"place": kind, "name": f"Synthetic place {number}"},
        })
    return json.dumps({"elements": elements}).encode()


def weather() -> bytes:
    stamp = now().replace(minute=(now().minute // 15) * 15, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M")
    return json.dumps({
        "latitude": LAT, "longitude": LON,
        "current": {"time": stamp, "interval": 900, "wind_speed_10m": 3.0, "wind_direction_10m": 270},
    }).encode()


class FakeFetch:
    def __init__(self, roads=None, wind=None):
        self.roads = roads if roads is not None else overpass_grid()
        self.wind = wind if wind is not None else weather()
        self.calls = []

    def __call__(self, url, data, timeout_s):
        self.calls.append((url, data is not None, timeout_s))
        assert timeout_s <= 20
        body = self.roads if data is not None else self.wind
        if isinstance(body, Exception):
            raise body
        return body


def test_builds_a_valid_current_scenario(tmp_path) -> None:
    fetch = FakeFetch()
    scenario = LiveScenarioBuilder(fetch).build((snapshot(),), (LON + 0.01, LAT))
    inputs = scenario.inputs
    assert inputs.scenario_type == "current" and inputs.scenario_id.startswith("scenario_live_")
    assert inputs.wind.valid_at == inputs.forecast_reference_time
    assert inputs.metric_crs == "EPSG:32636"
    west, south, east, north = inputs.bounds
    assert 15 < (north - south) * 110.574 < 17
    assert {item.observation_type for item in inputs.observations} == {"active_fire"}
    assert all(item.received_at <= inputs.forecast_reference_time for item in inputs.observations)
    assert all(source.available_by(inputs.forecast_reference_time) for source in inputs.sources)
    assert inputs.spread_rate_assumption is not None and "ASSUMPTION" in inputs.spread_rate_assumption.basis
    assert 0 < len(inputs.road_network.edges) <= 5000
    nodes = unique_nodes(inputs.road_network)
    assert 1 <= len(scenario.evacuation_points) <= 4 and scenario.demonstration_start_positions
    for location in (*scenario.demonstration_start_positions, *scenario.evacuation_points):
        assert nodes.get(location.position.coordinates) is not None
    for destination in scenario.evacuation_points:
        assert destination.verification_status == "unverified" and eligible_destination(destination, "current")
    assert scenario.name.startswith("Current event · live data")
    assert "Assumptions:" in scenario.description
    assert [call[1] for call in fetch.calls] == [True, False]


def test_live_graph_includes_walking_ways_within_budget(monkeypatch) -> None:
    scenario = LiveScenarioBuilder(FakeFetch(roads=overpass_grid(footways=True))).build((snapshot(),), (LON + 0.01, LAT))
    edges = scenario.inputs.road_network.edges
    highways = {edge.tags["highway"] for edge in edges if edge.modes == {"walking"}}
    assert highways == {"footway", "path"}
    assert all(edge.walking_time_s is not None for edge in edges if "walking" in edge.modes)
    driving_nodes = {node for edge in edges if "driving" in edge.modes for node in (edge.from_node_id, edge.to_node_id)}
    nodes = unique_nodes(scenario.inputs.road_network)
    for location in (*scenario.demonstration_start_positions, *scenario.evacuation_points):
        assert nodes.get(location.position.coordinates) in driving_nodes
    road_source = next(item for item in scenario.inputs.sources if item.source_id.startswith("osm_"))
    assert not any("walking budget" in item for item in road_source.limitations)

    # Over the walking budget: paths and tracks go first, the car graph is unchanged.
    monkeypatch.setattr(live_scenarios, "MAX_PEDESTRIAN_EDGES", 30)
    trimmed = LiveScenarioBuilder(FakeFetch(roads=overpass_grid(footways=True))).build((snapshot(),), (LON + 0.01, LAT))
    edges = trimmed.inputs.road_network.edges
    assert {edge.tags["highway"] for edge in edges if edge.modes == {"walking"}} == {"footway"}
    road_source = next(item for item in trimmed.inputs.sources if item.source_id.startswith("osm_"))
    assert any("walking budget: path, track, bridleway" in item for item in road_source.limitations)
    monkeypatch.setattr(live_scenarios, "MAX_PEDESTRIAN_EDGES", 0)
    bare = LiveScenarioBuilder(FakeFetch(roads=overpass_grid(footways=True))).build((snapshot(),), (LON + 0.01, LAT))
    assert all("driving" in edge.modes for edge in bare.inputs.road_network.edges)


def test_detection_selection_errors() -> None:
    builder = LiveScenarioBuilder(FakeFetch())
    with pytest.raises(LiveScenarioError) as far:
        builder.build((snapshot(),), (LON + 0.5, LAT))
    assert (far.value.status_code, far.value.code) == (422, "no_live_hotspot")
    with pytest.raises(LiveScenarioError) as low:
        builder.build((snapshot(hotspots(confidence="low")),), (LON, LAT))
    assert low.value.code == "no_live_hotspot"
    with pytest.raises(LiveScenarioError) as old:
        builder.build((snapshot(hotspots(age=timedelta(hours=30))),), (LON, LAT))
    assert old.value.code == "no_live_hotspot"
    with pytest.raises(LiveScenarioError) as stale:
        builder.build((snapshot(state="stale"),), (LON, LAT))
    assert (stale.value.status_code, stale.value.code) == (503, "live_fires_unavailable")


def test_provider_failures_are_explicit() -> None:
    roads = FakeFetch(roads=URLError("down"))
    with pytest.raises(LiveScenarioError) as road:
        LiveScenarioBuilder(roads).build((snapshot(),), (LON, LAT))
    assert (road.value.status_code, road.value.code) == (502, "road_data_unavailable")
    assert len(roads.calls) == len(live_scenarios.OVERPASS_URLS)
    partial = json.dumps({"remark": "runtime error: Query timed out", "elements": []}).encode()
    with pytest.raises(LiveScenarioError) as timed_out:
        LiveScenarioBuilder(FakeFetch(roads=partial)).build((snapshot(),), (LON, LAT))
    assert timed_out.value.code == "road_data_unavailable"
    with pytest.raises(LiveScenarioError) as wind:
        LiveScenarioBuilder(FakeFetch(wind=TimeoutError())).build((snapshot(),), (LON, LAT))
    assert (wind.value.status_code, wind.value.code) == (502, "weather_data_unavailable")
    with pytest.raises(LiveScenarioError) as empty:
        LiveScenarioBuilder(FakeFetch(roads=b'{"elements": []}')).build((snapshot(),), (LON, LAT))
    assert empty.value.code == "no_live_road_network"


def test_current_warning_names_unverified_destinations() -> None:
    assert any("Current event from live data" in item for item in route_warnings(60, current=True))


def test_api_creates_persists_and_runs_a_live_scenario(tmp_path, check_openapi) -> None:
    private, public = tmp_path / "private", tmp_path / "public"
    app = create_app(private, artifacts=public, fire_provider=FakeProvider(), live_builder=LiveScenarioBuilder(FakeFetch()))
    with TestClient(app) as client:
        body = {"position": {"type": "Point", "coordinates": [LON + 0.01, LAT]}}
        created = client.post("/api/live-scenarios", json=body)
        assert created.status_code == 201, created.json()
        check_openapi(client, created, "/api/live-scenarios", "createLiveScenario", request=body)
        detail = created.json()
        scenario_id = detail["scenario_id"]
        assert detail["scenario_type"] == "current"
        assert scenario_id in {item["scenario_id"] for item in client.get("/api/scenarios").json()}
        assert (private / "live_scenarios" / f"{scenario_id}.json").is_file()

        option = detail["initial_observations"][0]
        assert option["received_at"] == detail["reference_time"]
        incident = client.post("/api/incidents", json={"scenario_id": scenario_id}).json()
        command = {
            "initial_observation": {"kind": "catalog_observation", **{k: option[k] for k in ("observation_id", "source_id")}},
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

        outcomes = []
        for start in detail["demonstration_start_positions"]:
            route = client.post("/api/routes", json={
                "incident_id": incident["incident_id"], "forecast_id": forecast_id, "origin": start["position"],
                "departure_time": detail["reference_time"], "travel_mode": "driving",
            }).json()
            outcomes.append(route)
            assert route["status"] in ("route_found", "no_route", "insufficient_data"), route
        assert any(item["status"] == "route_found" for item in outcomes), outcomes
        assert all(any("Current event from live data" in w for w in item["warnings"]) for item in outcomes)

        assessed = client.post("/api/location/assessment", json={
            "position": {"type": "Point", "coordinates": [LON, LAT]}, "source": "manual",
        })
        assert assessed.json()["status"] == "active_hazard", assessed.json()
        assert assessed.json()["incident_id"] == incident["incident_id"]

    assert scenario_id in load_scenarios(private)


def test_api_errors(tmp_path, check_openapi) -> None:
    app = create_app(tmp_path / "p1", artifacts=tmp_path / "a1", fire_provider=FakeProvider(), live_builder=LiveScenarioBuilder(FakeFetch()))
    with TestClient(app) as client:
        body = {"position": {"type": "Point", "coordinates": [LON + 1, LAT]}}
        missing = client.post("/api/live-scenarios", json=body)
        assert missing.status_code == 422 and missing.json()["error"]["code"] == "no_live_hotspot"
        assert missing.headers["Cache-Control"] == "no-store"
        check_openapi(client, missing, "/api/live-scenarios", "createLiveScenario", request=body)
        invalid = client.post("/api/live-scenarios", json={"position": {"type": "Point", "coordinates": [200, 0]}})
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "invalid_request"
    failing = LiveScenarioBuilder(FakeFetch(roads=URLError("down")))
    with TestClient(create_app(tmp_path / "p2", artifacts=tmp_path / "a2", fire_provider=FakeProvider(), live_builder=failing)) as client:
        body = {"position": {"type": "Point", "coordinates": [LON, LAT]}}
        failed = client.post("/api/live-scenarios", json=body)
        assert failed.status_code == 502 and failed.json()["error"]["code"] == "road_data_unavailable"
        check_openapi(client, failed, "/api/live-scenarios", "createLiveScenario", request=body)


def test_damaged_live_files_are_skipped(tmp_path) -> None:
    folder = tmp_path / "live_scenarios"
    folder.mkdir()
    (folder / "scenario_live_broken.json").write_text("{}", encoding="utf-8")
    scenario = LiveScenarioBuilder(FakeFetch()).build((snapshot(),), (LON, LAT))
    (folder / "scenario_live_renamed.json").write_text(scenario.model_dump_json(), encoding="utf-8")
    loaded = load_scenarios(tmp_path)
    assert not any(key.startswith("scenario_live_") for key in loaded)
