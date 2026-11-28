"""Live fire map layer tests. Hotspot positions are synthetic test data."""

from contextlib import ExitStack
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import live_fires, live_layer, main
from app.live_fires import Hotspot, SourceSnapshot


BBOX = "22.0,44.0,40.5,52.5"
PATH = "/api/live-fires"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tests must not perform network I/O")
    monkeypatch.setattr(live_fires, "urlopen", refuse)
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "1")


def now():
    return datetime.now(UTC)


def hotspot(lon=30.5, lat=50.4, age=timedelta(hours=1), source_id="firms_viirs_noaa20_nrt", confidence="nominal", frp=4.2):
    return Hotspot(source_id, lon, lat, now() - age, confidence, frp)


def snapshot(state="current", hotspots=(), source_id="firms_viirs_noaa20_nrt"):
    updated = None if state == "failed" else now() - (timedelta(minutes=30) if state == "current" else timedelta(hours=5))
    return SourceSnapshot(source_id, "Test source " + source_id, state, updated, now(), tuple(hotspots))


class FakeProvider:
    def __init__(self, *snapshots, error=None):
        self.value = snapshots or (snapshot(),)
        self.error = error
        self.calls = 0

    def snapshots(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.value


@pytest.fixture
def client_for(tmp_path):
    with ExitStack() as stack:
        def make(provider=None):
            folder = tmp_path / f"app{len(stack._exit_callbacks)}"
            app = main.create_app(folder / "private", artifacts=folder / "public", fire_provider=provider)
            return stack.enter_context(TestClient(app))
        yield make


def layer(client, bbox=BBOX, check=None):
    response = client.get(PATH, params={"bbox": bbox})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "public, max-age=120"
    if check is not None:
        check(client, response, PATH, "listLiveFires")
    return response.json()


def test_available_layer_returns_points_inside_the_box_and_window(client_for, check_openapi):
    inside = hotspot(24.05, 49.02, frp=18.4, confidence="high")
    provider = FakeProvider(
        snapshot(hotspots=[inside, hotspot(10.0, 49.0), hotspot(24.0, 60.0), hotspot(30.0, 50.0, age=timedelta(hours=25))]),
        snapshot("stale", [hotspot(36.2, 47.9, age=timedelta(hours=20), source_id="firms_viirs_noaa21_nrt", frp=None)],
                 source_id="firms_viirs_noaa21_nrt"),
    )
    result = layer(client_for(provider), check=check_openapi)
    assert (result["status"], result["reason"], result["provider"]) == ("available", None, "nasa_firms")
    assert result["attribution"] == live_fires.FIRMS_ATTRIBUTION
    assert [item["status"] for item in result["sources"]] == ["current", "stale"]
    assert result["max_observation_age_s"] == 86400
    assert (result["count"], result["truncated"]) == (2, False)
    features = result["features"]["features"]
    assert result["features"]["type"] == "FeatureCollection"
    assert [item["geometry"]["coordinates"] for item in features] == [[24.05, 49.02], [36.2, 47.9]]
    first = features[0]
    assert first["type"] == "Feature" and first["geometry"]["type"] == "Point"
    assert first["properties"]["confidence"] == "high" and first["properties"]["frp_mw"] == 18.4
    assert first["properties"]["observed_at"].endswith("Z")
    assert result["latest_observation_at"] == first["properties"]["observed_at"]
    assert features[1]["properties"] == {
        "source_id": "firms_viirs_noaa21_nrt", "observed_at": features[1]["properties"]["observed_at"],
        "confidence": "nominal", "frp_mw": None,
    }


def test_box_edges_are_inclusive_and_future_points_beyond_skew_are_excluded(client_for):
    provider = FakeProvider(snapshot(hotspots=[
        hotspot(22.0, 44.0), hotspot(40.5, 52.5), hotspot(30.0, 50.0, age=-timedelta(minutes=30)),
        hotspot(30.0, 50.0, age=-timedelta(minutes=2)),
    ]))
    result = layer(client_for(provider))
    assert result["count"] == 3


def test_features_are_newest_first_and_capped(client_for, monkeypatch):
    monkeypatch.setattr(live_layer, "MAX_FEATURES", 5)
    points = [hotspot(30.0 + index * 0.01, 50.0, age=timedelta(minutes=index)) for index in range(8)]
    result = layer(client_for(FakeProvider(snapshot(hotspots=reversed(points)))))
    assert (result["count"], result["truncated"]) == (8, True)
    features = result["features"]["features"]
    assert len(features) == 5
    times = [item["properties"]["observed_at"] for item in features]
    assert times == sorted(times, reverse=True)
    assert features[0]["geometry"]["coordinates"] == [30.0, 50.0]


def test_default_cap_is_3000(client_for):
    points = [hotspot(30.0 + index * 1e-4, 50.0, age=timedelta(seconds=index)) for index in range(3001)]
    result = layer(client_for(FakeProvider(snapshot(hotspots=points))))
    assert (result["count"], result["truncated"], len(result["features"]["features"])) == (3001, True, 3000)


def test_only_stale_sources_still_return_points_marked_stale(client_for, check_openapi):
    result = layer(client_for(FakeProvider(snapshot("stale", [hotspot()]), snapshot("failed", source_id="b"))),
                   check=check_openapi)
    assert (result["status"], result["reason"], result["count"]) == ("available", "observations_stale", 1)
    assert [item["status"] for item in result["sources"]] == ["stale", "failed"]


def test_current_source_without_points_is_available_and_empty(client_for):
    result = layer(client_for(FakeProvider(snapshot())))
    assert (result["status"], result["reason"], result["count"]) == ("available", None, 0)
    assert result["features"]["features"] == [] and result["latest_observation_at"] is None


def test_all_failed_sources_are_unavailable(client_for, check_openapi):
    provider = FakeProvider(snapshot("failed"), snapshot("failed", source_id="firms_viirs_noaa21_nrt"))
    result = layer(client_for(provider), check=check_openapi)
    assert (result["status"], result["reason"], result["count"]) == ("unavailable", "provider_unavailable", 0)
    assert [item["status"] for item in result["sources"]] == ["failed", "failed"]
    assert result["features"]["features"] == []


def test_provider_exception_is_unavailable(client_for, check_openapi):
    result = layer(client_for(FakeProvider(error=RuntimeError("boom"))), check=check_openapi)
    assert (result["status"], result["reason"], result["sources"]) == ("unavailable", "provider_unavailable", [])


def test_disabled_live_observations(client_for, monkeypatch, check_openapi):
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "0")
    result = layer(client_for(), check=check_openapi)
    assert (result["status"], result["reason"], result["count"]) == ("unavailable", "live_observations_disabled", 0)
    assert result["sources"] == [] and result["features"]["features"] == []


@pytest.mark.parametrize("bbox", [
    "", "1,2,3", "1,2,3,4,5", "a,44,40,52", "22,44,nan,52", "22,44,inf,52", "22,44,22,52", "40,44,22,52",
    "22,52,40,44", "-181,44,-170,52", "170,44,181,52", "22,-91,30,-80", "22,80,30,91", "0,30,30.5,40", "0,30,10,60.5",
    "22;44;40;52", "x" * 201,
])
def test_invalid_bbox_returns_the_error_envelope(client_for, bbox, check_openapi):
    provider = FakeProvider()
    client = client_for(provider)
    response = client.get(PATH, params={"bbox": bbox})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert response.headers["Cache-Control"] == "no-store"
    check_openapi(client, response, PATH, "listLiveFires")
    assert provider.calls == 0


def test_missing_bbox_is_invalid(client_for):
    response = client_for(FakeProvider()).get(PATH)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("bbox", ["-180,-90,-150,-60", "150,60,180,90", " 22.0 , 44 ,52,52.5", "0,30,30,60"])
def test_valid_bbox_edges(bbox):
    west, south, east, north = live_layer.parse_bbox(bbox)
    assert west < east and south < north
