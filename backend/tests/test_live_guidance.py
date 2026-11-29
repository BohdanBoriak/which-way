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
    user = (LON + 0.0331, LAT + 0.0213)  # ~3.4 km from the detection, beyond the default 1000 m
    with client_for(tmp_path, fetch) as client:
        response = client.post("/api/live-guidance", json=point(*user))
        body = response.json()
        assert body["status"] == "no_nearby_threat" and body["reason"] is None
        assert body["threat_radius_m"] == 1000 and body["distance_m"] > 1000 and body["hotspot"] is not None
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
