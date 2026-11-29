"""Public live guidance: reuse or build a live forecast for the detection nearest to a citizen's point (no network)."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app import live_fires, live_scenarios
from app.live_scenarios import LiveScenarioBuilder, LiveScenarioError, scenario_bounds
from app.main import create_app
from tests.test_live_scenarios import LAT, LON, FakeFetch, FakeProvider, hotspots


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tests must not perform network I/O")
    monkeypatch.setattr(live_fires, "urlopen", refuse)
    monkeypatch.setattr(live_scenarios, "urlopen", refuse)
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "1")
    monkeypatch.setenv("WHICH_WAY_LOCATION_SEARCH_RADIUS_M", "50000")


def point(lon, lat):
    return {"position": {"type": "Point", "coordinates": [lon, lat]}}


def client_for(tmp_path, fetch=None, provider=None):
    app = create_app(
        tmp_path / "private", artifacts=tmp_path / "public", fire_provider=provider or FakeProvider(),
        live_builder=LiveScenarioBuilder(fetch or FakeFetch()),
    )
    return TestClient(app)


def test_builds_then_reuses_and_routes_from_an_off_node_point(tmp_path, monkeypatch, check_openapi) -> None:
    monkeypatch.setenv("WHICH_WAY_LIVE_GUIDANCE_THREAT_RADIUS_M", "30000")  # the user point is ~3.4 km away
    fetch = FakeFetch()
    user = (LON + 0.0331, LAT + 0.0213)
    with client_for(tmp_path, fetch) as client:
        first = client.post("/api/live-guidance", json=point(*user))
        assert first.status_code == 200 and first.headers["Cache-Control"] == "no-store"
        check_openapi(client, first, "/api/live-guidance", "requestLiveGuidance", request=point(*user))
        body = first.json()
        assert body["status"] == "ready", body
        assert body["reused"] is False and 0 < body["distance_m"] < 5000
        assert body["hotspot"]["confidence"] in ("nominal", "high")
        assert any("not verified as safe" in item for item in body["limitations"])
        detail = client.get(f"/api/scenarios/{body['scenario_id']}").json()
        west, south, east, north = detail["bounds"]
        assert west < user[0] < east and south < user[1] < north

        incident = client.get(f"/api/incidents/{body['incident_id']}").json()
        assert incident["forecast_id"] == body["forecast_id"]
        route = client.post("/api/routes", json={
            "incident_id": body["incident_id"], "forecast_id": body["forecast_id"],
            "origin": {"type": "Point", "coordinates": list(user)}, "departure_time": detail["reference_time"],
            "travel_mode": "driving",
        }).json()
        assert route["status"] in ("route_found", "no_route"), route

        again = client.post("/api/live-guidance", json=point(user[0] + 0.002, user[1])).json()
        assert again["status"] == "ready" and again["reused"] is True
        assert again["incident_id"] == body["incident_id"]
        assert len(fetch.calls) == 2  # one Overpass and one weather download in total

        assessed = client.post("/api/location/assessment", json={**point(LON, LAT), "source": "manual"}).json()
        assert assessed["status"] == "active_hazard"


def test_explicit_outcomes(tmp_path, monkeypatch, check_openapi) -> None:
    monkeypatch.setenv("WHICH_WAY_LIVE_GUIDANCE_THREAT_RADIUS_M", "30000")
    with client_for(tmp_path / "a") as client:
        far = client.post("/api/live-guidance", json=point(LON + 2, LAT))
        assert far.json()["status"] == "no_live_hotspot"
        wide = client.post("/api/live-guidance", json=point(LON + 0.415, LAT))  # ~29.4 km east
        assert wide.status_code == 422 and wide.json()["error"]["code"] == "live_area_too_large"
        check_openapi(client, wide, "/api/live-guidance", "requestLiveGuidance", request=point(LON + 0.415, LAT))
    with client_for(tmp_path / "b", FakeFetch(roads=OSError("down"))) as client:
        failed = client.post("/api/live-guidance", json=point(LON, LAT)).json()
        assert (failed["status"], failed["reason"]) == ("unavailable", "road_data_unavailable")
        assert failed["incident_id"] is None and failed["hotspot"] is not None
    monkeypatch.setenv("WHICH_WAY_LIVE_GUIDANCE_BUILDS_PER_HOUR", "0")
    with client_for(tmp_path / "c") as client:
        limited = client.post("/api/live-guidance", json=point(LON, LAT)).json()
        assert (limited["status"], limited["reason"]) == ("unavailable", "build_limit")
    low = FakeProvider()
    low.value = (replace(low.value[0], hotspots=hotspots(confidence="low")),)
    with client_for(tmp_path / "e", provider=low) as client:
        assert client.post("/api/live-guidance", json=point(LON, LAT)).json()["status"] == "no_live_hotspot"


def test_disabled_live_observations(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "0")
    with TestClient(create_app(tmp_path / "p", artifacts=tmp_path / "a")) as client:
        result = client.post("/api/live-guidance", json=point(LON, LAT)).json()
        assert (result["status"], result["reason"]) == ("unavailable", "live_observations_disabled")


def test_included_point_widens_the_area_within_limits() -> None:
    anchor = hotspots()[0]
    bounds, crs, _ = scenario_bounds(anchor, (LON + 0.2, LAT + 0.1))
    assert bounds[2] > LON + 0.2 and bounds[3] > LAT + 0.1 and crs == "EPSG:32636"
    with pytest.raises(LiveScenarioError) as error:
        scenario_bounds(anchor, (LON + 0.5, LAT))
    assert error.value.code == "live_area_too_large"


def test_false_trigger_guard_builds_nothing_beyond_the_threat_radius(tmp_path, check_openapi) -> None:
    fetch = FakeFetch()
    user = (LON + 0.06, LAT + 0.02)  # ~4.8 km from the detection, beyond the default 3000 m
    with client_for(tmp_path, fetch) as client:
        response = client.post("/api/live-guidance", json=point(*user))
        body = response.json()
        assert body["status"] == "no_nearby_threat" and body["reason"] is None
        assert body["threat_radius_m"] == 3000 and body["distance_m"] > 3000 and body["hotspot"] is not None
        assert body["incident_id"] is None and body["forecast_id"] is None
        assert fetch.calls == []  # no Overpass or weather download, nothing built
        check_openapi(client, response, "/api/live-guidance", "requestLiveGuidance", request=point(*user))
        near = client.post("/api/live-guidance", json=point(LON + 0.005, LAT)).json()  # ~330 m away
        assert near["status"] in ("ready", "pending"), near


def test_threat_radius_setting_is_validated(monkeypatch) -> None:
    from app.live_guidance import threat_radius_m
    monkeypatch.setenv("WHICH_WAY_LIVE_GUIDANCE_THREAT_RADIUS_M", "50")
    with pytest.raises(ValueError):
        threat_radius_m()
    monkeypatch.setenv("WHICH_WAY_LIVE_GUIDANCE_THREAT_RADIUS_M", "2500")
    assert threat_radius_m() == 2500


class _Status:
    def __init__(self, status):
        self.status = status


class _Accepted:
    def __init__(self, forecast_id):
        self.forecast_id = forecast_id


class _Incident:
    def __init__(self, incident_id):
        self.incident_id = incident_id


class _SlowWorld:
    """In-memory registry, store and orchestrator. The first forecast keeps running; later ones complete."""

    def __init__(self, scenario, build_error=None):
        self.scenario = scenario
        self.build_error = build_error
        self.scenes = {}
        self.builds = 0
        self.started = []

    def build(self, snapshots, position, **kwargs):
        self.builds += 1
        if self.build_error is not None:
            raise self.build_error
        return self.scenario

    def register(self, scenario):
        pass  # not in the catalog, so a later request cannot reuse it and builds its own

    def ensure_capacity(self):
        pass

    def create(self, scenario_id):
        return _Incident(f"incident_{len(self.started)}")

    def list_active(self):
        return []

    def enqueue(self, incident_id, scenario, command):
        self.started.append(f"forecast_{len(self.started)}")
        return _Accepted(self.started[-1])

    def status(self, forecast_id):
        return _Status("running" if forecast_id == "forecast_0" else "completed")


def _service(world, budget_s):
    from app.live_guidance import LiveGuidanceService
    return LiveGuidanceService(
        provider=FakeProvider(), builder=world, registry=world, scenes=world.scenes, store=world,
        orchestrator=world, window=lambda forecast_id: None, radius_m=50000, max_builds_per_hour=20,
        threat_radius=3000, budget_s=budget_s,
    )


def test_polling_a_running_forecast_does_not_block_other_builds() -> None:
    """The build lock must not be held while a started forecast is polled until the request deadline."""
    import asyncio
    import time
    provider = FakeProvider()
    scenario = LiveScenarioBuilder(FakeFetch()).build(provider.snapshots(), (LON, LAT), include_position=True)
    world = _SlowWorld(scenario)
    service = _service(world, budget_s=3.0)

    async def both():
        first = asyncio.create_task(service.guide((LON, LAT)))
        await asyncio.sleep(0.2)  # the first request has started its forecast and is polling it
        started = time.monotonic()
        second = await service.guide((LON + 0.001, LAT))
        waited = time.monotonic() - started
        return await first, second, waited

    first, second, waited = asyncio.run(both())
    assert first.status == "pending" and second.status == "ready", (first, second)
    assert waited < 1.5, waited
    assert world.builds == 2


def test_an_unexpected_build_failure_is_an_explicit_unavailable_result() -> None:
    import asyncio
    world = _SlowWorld(None, build_error=KeyError("lon"))
    result = asyncio.run(_service(world, budget_s=1.0).guide((LON, LAT)))
    assert result.status == "unavailable" and result.incident_id is None and result.hotspot is not None
    assert world.builds == 1


def test_widened_bounds_do_not_reveal_the_exact_position() -> None:
    """A widened area is public (scenario list, manifest); its edges must not be the position plus a fixed margin."""
    from app.live_scenarios import INCLUDE_MARGIN_M
    anchor = hotspots()[0]
    user = (LON + 0.1234567, LAT + 0.0876543)
    bounds, _, _ = scenario_bounds(anchor, user)
    west, south, east, north = bounds
    assert west < user[0] < east and south < user[1] < north
    exact_north = user[1] + INCLUDE_MARGIN_M / 110_574.0
    assert abs(north - exact_north) > 1e-4
    assert round(north / 0.02) * 0.02 == pytest.approx(north, abs=1e-6)


def test_completed_forecasts_leave_the_inflight_set() -> None:
    """A completed forecast is found through its active incident; keeping it would re-verify it on every request."""
    import asyncio
    provider = FakeProvider()
    scenario = LiveScenarioBuilder(FakeFetch()).build(provider.snapshots(), (LON, LAT), include_position=True)
    world = _SlowWorld(scenario)
    world.status = lambda forecast_id: _Status("completed")
    service = _service(world, budget_s=1.0)
    service.scenes[scenario.inputs.scenario_id] = scenario
    service.inflight.add((scenario.inputs.scenario_id, "incident_x", "forecast_x"))
    assert service._reusable((LON, LAT), (LON, LAT)) is None
    assert service.inflight == set()


def _aged(scenario, number, hours_ago):
    from datetime import UTC, datetime, timedelta
    inputs = scenario.inputs.model_copy(update={
        "scenario_id": f"scenario_live_test_{number:03d}",
        "forecast_reference_time": datetime.now(UTC) - timedelta(hours=hours_ago),
    })
    return scenario.model_copy(update={"inputs": inputs})


def test_the_live_catalog_prunes_old_unused_scenarios(tmp_path) -> None:
    from app.live_scenarios import LiveScenarioRegistry
    base = LiveScenarioBuilder(FakeFetch()).build(FakeProvider().snapshots(), (LON, LAT))
    scenes = {}
    in_use = {"scenario_live_test_000"}
    registry = LiveScenarioRegistry(tmp_path, scenes, limit=3, protected=lambda: set(in_use))
    for number, hours in ((0, 9), (1, 8), (2, 7)):
        registry.register(_aged(base, number, hours))
    folder = tmp_path / "live_scenarios"
    registry.register(_aged(base, 3, 2))  # full: the oldest unused one (001) goes, the protected 000 stays
    assert sorted(scenes) == ["scenario_live_test_000", "scenario_live_test_002", "scenario_live_test_003"]
    assert not (folder / "scenario_live_test_001.json").exists()
    assert (folder / "scenario_live_test_000.json").exists()
    in_use.update(scenes)
    with pytest.raises(LiveScenarioError) as error:
        registry.ensure_capacity()
    assert error.value.code == "live_scenario_limit"
    in_use.clear()
    registry.register(_aged(base, 4, 0))  # young scenarios are never pruned; 000 (oldest) goes
    assert "scenario_live_test_000" not in scenes and len(scenes) == 3


def test_a_full_live_catalog_is_reported_before_any_download(tmp_path) -> None:
    import asyncio
    from app.live_scenarios import LiveScenarioRegistry
    base = LiveScenarioBuilder(FakeFetch()).build(FakeProvider().snapshots(), (LON, LAT))
    world = _SlowWorld(base)
    service = _service(world, budget_s=1.0)
    service.registry = LiveScenarioRegistry(tmp_path, world.scenes, limit=1)
    service.registry.register(_aged(base, 0, 0))  # young, so it cannot be pruned
    result = asyncio.run(service.guide((LON, LAT)))
    assert (result.status, result.reason) == ("unavailable", "live_scenario_limit")
    assert world.builds == 0 and not service.builds  # no download, no build slot used


def test_downloads_share_one_deadline(monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(live_scenarios, "_monotonic", lambda: clock[0])
    timeouts = []

    def fetch(url, data, timeout_s):
        timeouts.append(timeout_s)
        if len(timeouts) == 1:
            clock[0] += 20  # the first Overpass instance times out
            raise TimeoutError("slow")
        clock[0] += 4.5
        return FakeFetch().roads

    with pytest.raises(LiveScenarioError) as error:
        LiveScenarioBuilder(fetch).build(FakeProvider().snapshots(), (LON, LAT), deadline=1025.0)
    assert timeouts == [20.0, 5.0]  # the second instance gets only what is left; weather has < 1 s and is skipped
    assert error.value.code == "weather_data_unavailable"


def test_http_fetch_bounds_each_read_by_the_time_left(monkeypatch) -> None:
    clock = [0.0]
    monkeypatch.setattr(live_scenarios, "_monotonic", lambda: clock[0])
    socket_timeouts = []

    class Sock:
        def settimeout(self, value):
            socket_timeouts.append(value)

    class Response:
        def __init__(self):
            self.fp = type("Fp", (), {"raw": type("Raw", (), {"_sock": Sock()})()})()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read1(self, size):
            assert size <= 64 * 1024
            clock[0] += 3.0
            return b"x" * 10

    monkeypatch.setattr(live_scenarios, "urlopen", lambda request, timeout: Response())
    with pytest.raises(TimeoutError):
        live_scenarios.http_fetch("https://overpass.invalid/api", b"data=1", 10.0)
    assert socket_timeouts == [10.0, 7.0, 4.0, 1.0]


def test_operator_build_failures_are_not_server_errors(tmp_path) -> None:
    import json as _json
    broken = _json.dumps({"elements": [{"type": "node", "lat": LAT, "lon": LON}]}).encode()  # a node without id
    with client_for(tmp_path, FakeFetch(roads=broken)) as client:
        response = client.post("/api/live-scenarios", json=point(LON, LAT))
        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_live_inputs"
