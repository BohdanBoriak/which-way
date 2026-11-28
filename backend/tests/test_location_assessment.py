"""Location assessment tests. Positions around Kyiv (lon 30.5, lat 50.4) are synthetic test data, not real users."""

import json
import logging
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError

import pytest
from fastapi.testclient import TestClient
from pyproj import Geod
from shapely.geometry import shape

from app import live_fires, main
from app.live_fires import Download, FirmsProvider, Hotspot, SourceSnapshot
from app.location import (
    MAX_ACCURACY_M, SERVICE_BOUNDS, HazardMatch, LocationAssessmentRequest, assess, hazard_onset, position_problem,
    uncertainty_m,
)
from app.scenarios import load_demo
from test_forecast_inputs import incident
from test_road_clock_integration import submit, terminal  # noqa: F401 - pytest fixture


GEOD = Geod(ellps="WGS84")
LON, LAT = 30.512345, 50.432109  # synthetic test position with distinctive digits
RADIUS = 20000.0
HEADER = "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tests must not perform network I/O")
    monkeypatch.setattr(live_fires, "urlopen", refuse)
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "1")
    monkeypatch.setenv("WHICH_WAY_LOCATION_SEARCH_RADIUS_M", str(int(RADIUS)))


def now():
    return datetime.now(UTC)


def iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def at(distance_m, azimuth=90.0):
    lon, lat, _ = GEOD.fwd(LON, LAT, azimuth, distance_m)
    return lon, lat


def hotspot(distance_m, azimuth=90.0, age=timedelta(hours=1), source_id="firms_viirs_noaa20_nrt", confidence="nominal"):
    lon, lat = at(distance_m, azimuth)
    return Hotspot(source_id, lon, lat, now() - age, confidence, 4.2)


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


def body(source="geolocation", lon=LON, lat=LAT, **changes):
    command = {"position": {"type": "Point", "coordinates": [lon, lat]}, "source": source}
    if source == "geolocation":
        command |= {"accuracy_m": 30.0, "observed_at": iso(now() - timedelta(seconds=20))}
    return command | changes


@pytest.fixture
def client_for(tmp_path):
    with ExitStack() as stack:
        def make(provider=None, **options):
            folder = tmp_path / f"app{len(stack._exit_callbacks)}"
            app = main.create_app(folder / "private", artifacts=folder / "public", fire_provider=provider, **options)
            return stack.enter_context(TestClient(app))
        yield make


def post(client, command):
    response = client.post("/api/location/assessment", json=command)
    if response.status_code == 200:
        assert response.headers["Cache-Control"] == "no-store"
    return response


def assessed(client_for, *snapshots, **changes):
    response = post(client_for(FakeProvider(*snapshots)), body(**changes))
    assert response.status_code == 200, response.text
    return response.json()


def assert_unverified(result):
    """No hotspot in range with a current source: coverage is unverified, never a no-hazard result."""
    assert (result["status"], result["reason"]) == ("insufficient_coverage", "coverage_unverified"), result
    assert result["observation_data"] is not None and result["observation_data"]["provider"] == "nasa_firms"
    assert result["observation_count"] == 0 and result["observations"] == []
    assert result["incident_id"] is None and result["forecast_id"] is None and result["first_hazard_at"] is None


# 1. Valid requests


@pytest.mark.parametrize("command", [
    body(),
    body("manual"),
    body("manual", accuracy_m=None),
    body("manual", accuracy_m=250.0, observed_at=None),
])
def test_valid_requests_without_hotspots_are_coverage_unverified_when_a_source_is_current(
        client_for, check_openapi, command):
    client = client_for(FakeProvider(snapshot()))
    response = post(client, command)
    assert response.status_code == 200, response.text
    check_openapi(client, response, "/api/location/assessment", "assessLocation", request=command)
    result = response.json()
    assert (result["status"], result["reason"]) == ("insufficient_coverage", "coverage_unverified")
    assert result["position_source"] == command["source"]
    assert result["search_radius_m"] == RADIUS
    assert result["effective_search_radius_m"] == RADIUS + (command.get("accuracy_m") or 0)
    assert result["observation_count"] == 0 and result["observations"] == []
    assert result["incident_id"] is None and result["forecast_id"] is None and result["first_hazard_at"] is None
    assert result["observation_data"]["provider"] == "nasa_firms"
    assert result["limitations"]


# 2. Invalid requests


def replace_position(**position):
    return body() | {"position": position}


@pytest.mark.parametrize("command", [
    body(lon=181), body(lon=-181), body(lat=-91), body(lat=91),
    body(lon="30.5"), body(lat="50.4"),
    replace_position(type="Point", coordinates=[LON, LAT, 100]),
    replace_position(type="Point", coordinates=[LON]),
    replace_position(type="Point", coordinates={"lat": LAT, "lon": LON}),
    replace_position(coordinates=[LON, LAT]),
    replace_position(type="Polygon", coordinates=[LON, LAT]),
    replace_position(type="Point", coordinates=[LON, LAT], crs="EPSG:4326"),
    body(extra="field"),
    body(source="gps"),
    body(accuracy_m=-1), body(accuracy_m=1e9), body(accuracy_m=[30]),
    body(observed_at=iso(now() + timedelta(minutes=10))),
    body(observed_at="2026-11-28T12:00:00"),
    body(observed_at="not a time"),
    {"source": "manual"},
])
def test_invalid_requests_return_the_error_envelope(client_for, command):
    provider = FakeProvider()
    response = post(client_for(provider), command)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert provider.calls == 0


@pytest.mark.parametrize("offset", ["+02:00", "+00:00"])
def test_position_time_requires_utc_designator(client_for, offset):
    text = (now() - timedelta(seconds=30)).replace(tzinfo=None).isoformat(timespec="seconds") + offset
    response = post(client_for(FakeProvider()), body(observed_at=text))
    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == "invalid_request"


def test_position_time_within_clock_skew_is_accepted(client_for):
    result = assessed(client_for, snapshot(), observed_at=iso(now() + timedelta(minutes=4)))
    assert_unverified(result)


# 3. Position quality


@pytest.mark.parametrize(("changes", "reason"), [
    ({"accuracy_m": 5001.0}, "position_too_uncertain"),
    ({"accuracy_m": None}, "position_too_uncertain"),
    ({"observed_at": iso(now() - timedelta(hours=1))}, "position_stale"),
    ({"observed_at": None}, "position_stale"),
    ({"accuracy_m": None, "observed_at": None}, "position_too_uncertain"),
])
def test_uncertain_or_stale_geolocation_is_insufficient_coverage(client_for, changes, reason):
    result = assessed(client_for, snapshot(), **changes)
    assert (result["status"], result["reason"]) == ("insufficient_coverage", reason)


def test_geolocation_without_position_time_is_stale(client_for):
    command = body()
    del command["observed_at"]
    response = post(client_for(FakeProvider(snapshot())), command)
    assert (response.json()["status"], response.json()["reason"]) == ("insufficient_coverage", "position_stale")


@pytest.mark.parametrize("changes", [{}, {"accuracy_m": None}, {"observed_at": None}, {"accuracy_m": 9000.0}])
def test_position_problem_rules(changes):
    moment = now()
    geolocation = LocationAssessmentRequest.model_validate(body() | changes)
    manual = LocationAssessmentRequest.model_validate(body("manual") | changes)
    expected = (None if not changes else "position_stale" if changes == {"observed_at": None}
                else "position_too_uncertain")
    assert position_problem(geolocation, moment) == expected
    assert position_problem(manual, moment) is None  # manual positions are not judged by accuracy or time


@pytest.mark.parametrize(("accuracy", "expected"), [
    (None, 0.0), (0.0, 0.0), (30.0, 30.0), (MAX_ACCURACY_M, MAX_ACCURACY_M), (MAX_ACCURACY_M + 1, MAX_ACCURACY_M),
    (200_000.0, MAX_ACCURACY_M), (1_000_000.0, MAX_ACCURACY_M),
])
@pytest.mark.parametrize("source", ["geolocation", "manual"])
def test_uncertainty_is_capped(source, accuracy, expected):
    command = LocationAssessmentRequest.model_validate(body(source) | {"accuracy_m": accuracy})
    assert MAX_ACCURACY_M == 5000
    assert uncertainty_m(command) == expected


@pytest.mark.parametrize("source", ["geolocation", "manual"])
def test_coarse_accuracy_does_not_widen_the_search_beyond_the_cap(client_for, source):
    result = assessed(client_for, snapshot(hotspots=[hotspot(RADIUS + 6000)]), source=source, accuracy_m=200_000.0)
    assert result["effective_search_radius_m"] == RADIUS + MAX_ACCURACY_M
    assert result["observation_count"] == 0


def test_geolocation_accuracy_at_limit_is_accepted(client_for):
    result = assessed(client_for, snapshot(), accuracy_m=5000.0)
    assert_unverified(result)
    assert result["effective_search_radius_m"] == RADIUS + 5000


@pytest.mark.parametrize("changes", [{"accuracy_m": 9000.0}, {"observed_at": iso(now() - timedelta(hours=1))}])
def test_nearby_observation_wins_over_position_quality(client_for, changes):
    result = assessed(client_for, snapshot(hotspots=[hotspot(1000)]), **changes)
    assert (result["status"], result["reason"]) == ("nearby_observations", None)
    assert result["observation_count"] == 1


# 4. Nearby hotspots


def test_nearby_hotspots_are_sorted_limited_and_described(client_for, check_openapi):
    spots = [hotspot(500 + 1500 * index, azimuth=37 * index) for index in range(12)][::-1]
    other = hotspot(3000, source_id="firms_viirs_noaa21_nrt", confidence="high")
    provider = FakeProvider(snapshot(hotspots=spots), snapshot(hotspots=[other], source_id="firms_viirs_noaa21_nrt"))
    client = client_for(provider)
    command = body()
    response = post(client, command)
    check_openapi(client, response, "/api/location/assessment", "assessLocation", request=command)
    result = response.json()
    assert (result["status"], result["reason"]) == ("nearby_observations", None)
    assert result["observation_count"] == 13
    observations = result["observations"]
    assert len(observations) == 10
    distances = [item["distance_m"] for item in observations]
    assert distances == sorted(distances)
    for item in observations:
        lon, lat = item["position"]["coordinates"]
        assert item["distance_m"] == pytest.approx(GEOD.inv(LON, LAT, lon, lat)[2], abs=0.1)
        assert item["observation_type"] == "thermal_anomaly" and item["provenance"] == "observed"
        assert item["observation_id"].startswith("obs_")
    assert distances[0] == pytest.approx(500, abs=0.1)
    assert len({item["observation_id"] for item in observations}) == 10
    assert {item["source_id"] for item in observations} == {"firms_viirs_noaa20_nrt", "firms_viirs_noaa21_nrt"}


def test_hotspots_from_stale_sources_are_not_used(client_for):
    result = assessed(client_for, snapshot("stale", [hotspot(100)]), snapshot(source_id="firms_viirs_noaa21_nrt"))
    assert_unverified(result)
    assert [item["status"] for item in result["observation_data"]["sources"]] == ["stale", "current"]


# 5. Distance


@pytest.mark.parametrize(("distance", "accuracy", "count"), [
    (50000, 30.0, 0),
    (RADIUS - 50, 30.0, 1),
    (RADIUS + 500, 30.0, 0),
    (RADIUS + 500, 1000.0, 1),
    (RADIUS + 4900, 5000.0, 1),
])
def test_search_radius_includes_position_uncertainty(client_for, distance, accuracy, count):
    result = assessed(client_for, snapshot(hotspots=[hotspot(distance, azimuth=200)]), accuracy_m=accuracy)
    assert result["observation_count"] == count
    if count:
        assert (result["status"], result["reason"]) == ("nearby_observations", None)
    else:
        assert_unverified(result)


# 6. Observation age


@pytest.mark.parametrize(("age", "count"), [
    (timedelta(hours=23, minutes=50), 1), (timedelta(hours=24, minutes=10), 0), (timedelta(days=3), 0),
    (-timedelta(minutes=30), 0),
])
def test_old_and_future_hotspots_are_ignored(client_for, age, count):
    result = assessed(client_for, snapshot(hotspots=[hotspot(1000, age=age)]))
    assert result["observation_count"] == count


# 7. Coverage


@pytest.mark.parametrize(("states", "status", "reason"), [
    (("stale", "stale"), "insufficient_coverage", "observations_stale"),
    (("stale", "failed"), "insufficient_coverage", "observations_stale"),
    (("failed", "failed"), "unavailable", "provider_unavailable"),
    (("failed", "current"), "insufficient_coverage", "coverage_unverified"),
    (("current", "failed"), "insufficient_coverage", "coverage_unverified"),
    (("stale", "current"), "insufficient_coverage", "coverage_unverified"),
    (("current", "current"), "insufficient_coverage", "coverage_unverified"),
])
def test_coverage_follows_source_states(client_for, states, status, reason):
    result = assessed(client_for, *(snapshot(state, source_id=f"source_{index}") for index, state in enumerate(states)))
    assert (result["status"], result["reason"]) == (status, reason)
    assert [item["status"] for item in result["observation_data"]["sources"]] == list(states)


@pytest.mark.parametrize(("lon", "lat"), [(-100.0, 40.0), (50.4, 30.5), (30.5, 80.0)])
@pytest.mark.parametrize("source", ["geolocation", "manual"])
def test_outside_service_bounds_does_not_query_the_provider(client_for, lon, lat, source):
    provider = FakeProvider(snapshot(hotspots=[hotspot(100)]))
    response = post(client_for(provider), body(source, lon=lon, lat=lat))
    result = response.json()
    assert (result["status"], result["reason"]) == ("insufficient_coverage", "outside_coverage")
    assert provider.calls == 0 and result["observation_data"] is None


def test_service_bounds_cover_europe_and_ukraine():
    west, south, east, north = SERVICE_BOUNDS
    assert west <= LON <= east and south <= LAT <= north


# 8-9. Real FIRMS adapter behind the endpoint


def firms_csv(*spots):
    lines = [HEADER]
    for lon, lat, when in spots:
        lines.append(f"{lat:.5f},{lon:.5f},330,0.4,0.4,{when:%Y-%m-%d},{when:%H%M},N,nominal,2.0NRT,290,3.1,D")
    return "\n".join(lines).encode()


def firms(default, **by_satellite):
    def fetch(url, timeout_s):
        result = next((value for key, value in by_satellite.items() if key in url), default)
        if isinstance(result, BaseException):
            raise result
        return result
    return FirmsProvider(fetch)


def fresh(body_bytes, age=timedelta(minutes=40)):
    return Download(body_bytes, now() - age)


@pytest.mark.parametrize("error", [
    HTTPError("https://firms.invalid", 500, "Server Error", None, None), URLError("unreachable"),
    TimeoutError("timed out"), ConnectionRefusedError(),
])
def test_provider_errors_on_every_source_are_unavailable(client_for, error):
    response = post(client_for(firms(error)), body())
    assert (response.json()["status"], response.json()["reason"]) == ("unavailable", "provider_unavailable")


def test_one_failed_satellite_does_not_hide_the_other(client_for):
    lon, lat = at(2000)
    provider = firms(fresh(firms_csv((lon, lat, now() - timedelta(hours=2)))), J1_VIIRS_C2_Europe=URLError("down"))
    result = post(client_for(provider), body()).json()
    assert result["status"] == "nearby_observations" and result["observation_count"] == 1
    assert [item["status"] for item in result["observation_data"]["sources"]] == ["failed", "current"]
    assert result["observations"][0]["source_id"] == "firms_viirs_noaa21_nrt"


@pytest.mark.parametrize(("download", "status", "reason"), [
    (fresh(firms_csv()), "insufficient_coverage", "coverage_unverified"),
    (fresh(firms_csv(), age=timedelta(hours=4)), "insufficient_coverage", "observations_stale"),
    (Download(firms_csv(), None), "insufficient_coverage", "observations_stale"),
    (fresh(b""), "unavailable", "provider_unavailable"),
    (fresh(b"latitude,longitude\n50.4,30.5\n"), "unavailable", "provider_unavailable"),
])
def test_empty_response_is_never_no_known_hazards(client_for, download, status, reason):
    result = post(client_for(firms(download)), body()).json()
    assert (result["status"], result["reason"]) == (status, reason)
    assert result["observation_data"] is not None and result["observation_count"] == 0


def test_header_only_file_with_fresh_last_modified_is_coverage_unverified(client_for):
    provider = firms(fresh(HEADER.encode(), age=timedelta(minutes=5)))
    result = post(client_for(provider), body()).json()
    assert_unverified(result)
    assert {item["status"] for item in result["observation_data"]["sources"]} == {"current"}
    assert result["observation_data"]["latest_observation_at"] is None


def test_all_rows_rejected_is_coverage_unverified(client_for):
    lon, lat = at(1000)
    rows = [HEADER, "broken,row", f"{lat},{lon},1,1,1,2026-02-30,0100,N,nominal,2,1,1,D",
            f"{lat},{lon},1,1,1,{now():%Y-%m-%d},12:00,N,nominal,2,1,1,D", f"{lat},{lon},1,1,1,{now():%Y-%m-%d},0100,N,85,2,1,1,D"]
    provider = firms(fresh("\n".join(rows).encode()))
    result = post(client_for(provider), body()).json()
    assert_unverified(result)
    assert all(item.rejected_rows == 8 and item.hotspots == () for item in provider.snapshots())


def test_hotspots_only_outside_the_search_radius_are_coverage_unverified(client_for):
    recent = now() - timedelta(hours=1)
    spots = [(*at(RADIUS + 2000, azimuth), recent) for azimuth in (0, 90, 180, 270)] + [(*at(150_000), recent)]
    provider = firms(fresh(firms_csv(*spots)))
    result = post(client_for(provider), body()).json()
    assert_unverified(result)
    assert result["observation_data"]["latest_observation_at"] is not None  # data exists, just not nearby
    assert all(len(item.hotspots) == 5 for item in provider.snapshots())


def test_partial_provider_availability_without_nearby_hotspots_is_coverage_unverified(client_for):
    provider = firms(fresh(firms_csv((*at(80_000), now() - timedelta(hours=1)))), J2_VIIRS_C2_Russia_Asia=URLError("down"))
    result = post(client_for(provider), body()).json()
    assert_unverified(result)
    assert [item["status"] for item in result["observation_data"]["sources"]] == ["current", "failed"]


def test_nearby_hotspots_from_a_current_firms_file_stay_nearby_observations(client_for):
    provider = firms(fresh(firms_csv((*at(900), now() - timedelta(hours=1)), (*at(RADIUS + 2000), now()))))
    result = post(client_for(provider), body()).json()
    assert (result["status"], result["reason"]) == ("nearby_observations", None)
    assert result["observation_count"] == 2  # one per satellite; the far hotspot is excluded
    assert all(item["distance_m"] == pytest.approx(900, abs=5) for item in result["observations"])


def test_cached_source_older_than_stale_after_gives_observations_stale(client_for, monkeypatch):
    """The wall clock passes STALE_AFTER while the monotonic cache TTL has not expired."""
    ticks = [1000.0]
    monkeypatch.setattr(live_fires, "time", type("T", (), {"monotonic": staticmethod(lambda: ticks[0])}))
    clock = [now()]
    calls = []

    def fetch(url, timeout_s):
        calls.append(url)
        return Download(firms_csv(), clock[0] - timedelta(minutes=30))

    provider = FirmsProvider(fetch, clock=lambda: clock[0])
    client = client_for(provider)
    assert_unverified(post(client, body("manual")).json())
    fetched = len(calls)
    clock[0] += live_fires.STALE_AFTER
    ticks[0] += 1
    result = post(client, body("manual")).json()
    assert len(calls) == fetched
    assert (result["status"], result["reason"]) == ("insufficient_coverage", "observations_stale")
    assert {item["status"] for item in result["observation_data"]["sources"]} == {"stale"}


def test_malformed_and_future_rows_are_skipped(client_for):
    lon, lat = at(1500)
    good = firms_csv((lon, lat, now() - timedelta(hours=1)), (lon, lat, now() + timedelta(hours=2)))
    payload = good + b"\nbroken,row\n" + f"{lat},{lon},1,1,1,2026-02-30,0100,N,nominal,2,1,1,D".encode()
    provider = firms(fresh(payload))
    result = post(client_for(provider), body()).json()
    assert result["status"] == "nearby_observations" and result["observation_count"] == 2  # one per satellite
    assert {item.rejected_rows for item in provider.snapshots()} == {6}  # 3 bad rows in each of 2 regions


# 9b. No FIRMS scenario ever produces no_known_hazards


SPOT_SETS = {
    "none": (),
    "near": (lambda: hotspot(1500),),
    "far": (lambda: hotspot(RADIUS + 8000), lambda: hotspot(90_000, azimuth=10)),
    "old": (lambda: hotspot(500, age=timedelta(hours=30)),),
    "future": (lambda: hotspot(500, age=-timedelta(hours=1)),),
}
POSITIONS = {
    "geolocation": {},
    "geolocation_uncertain": {"accuracy_m": 9000.0},
    "geolocation_stale": {"observed_at": None},
    "manual": {"source": "manual"},
    "manual_coarse": {"source": "manual", "accuracy_m": 200_000.0},
    "outside": {"source": "manual", "lon": -100.0, "lat": 40.0},
}
STATES = ("current", "stale", "failed")


def test_endpoint_never_reports_no_known_hazards_across_scenarios(client_for):
    provider = FakeProvider()
    client = client_for(provider)
    seen = set()
    for first in STATES:
        for second in STATES:
            for spots_name, spots in SPOT_SETS.items():
                for position_name, changes in POSITIONS.items():
                    hotspots = [make() for make in spots]
                    provider.value = (
                        snapshot(first, hotspots if first != "failed" else ()),
                        snapshot(second, hotspots if second != "failed" else (), source_id="firms_viirs_noaa21_nrt"),
                    )
                    response = post(client, body(**changes))
                    assert response.status_code == 200, response.text
                    result = response.json()
                    case = (first, second, spots_name, position_name)
                    assert result["status"] != "no_known_hazards", case
                    seen.add((result["status"], result["reason"]))
                    usable = "current" in (first, second) and spots_name == "near" and position_name != "outside"
                    assert (result["status"] == "nearby_observations") == usable, (case, result)
                    if result["status"] == "insufficient_coverage" and result["reason"] == "coverage_unverified":
                        assert result["observation_count"] == 0 and result["observation_data"] is not None, case
    assert {("nearby_observations", None), ("insufficient_coverage", "coverage_unverified"),
            ("insufficient_coverage", "observations_stale"), ("unavailable", "provider_unavailable"),
            ("insufficient_coverage", "outside_coverage"), ("insufficient_coverage", "position_too_uncertain"),
            ("insufficient_coverage", "position_stale")} <= seen


@pytest.mark.parametrize("download", [
    "header", "far", "near", "rejected", "stale", "undated", "error", "columnless",
])
@pytest.mark.parametrize("changes", [{}, {"source": "manual"}, {"accuracy_m": 9000.0}])
def test_firms_adapter_never_leads_to_no_known_hazards(client_for, download, changes):
    recent = now() - timedelta(hours=2)
    downloads = {
        "header": fresh(HEADER.encode()),
        "far": fresh(firms_csv((*at(RADIUS + 3000), recent))),
        "near": fresh(firms_csv((*at(700), recent))),
        "rejected": fresh(HEADER.encode() + b"\nbad,row\n"),
        "stale": fresh(firms_csv((*at(700), recent)), age=timedelta(hours=5)),
        "undated": Download(firms_csv(), None),
        "error": URLError("down"),
        "columnless": fresh(b"latitude,longitude\n50.4,30.5\n"),
    }
    result = post(client_for(firms(downloads[download])), body(**changes)).json()
    assert result["status"] != "no_known_hazards"
    if download == "near":
        assert (result["status"], result["observation_count"]) == ("nearby_observations", 2)
    if download in ("header", "far", "rejected") and not changes.get("accuracy_m"):
        assert_unverified(result)


@pytest.mark.parametrize("hazard_check_failed", [False, True])
@pytest.mark.parametrize("states", [(), ("current",), ("current", "failed"), ("stale",), ("failed",), None])
def test_assess_never_returns_no_known_hazards(states, hazard_check_failed):
    command = LocationAssessmentRequest.model_validate(body("manual"))
    snapshots = None if states is None else tuple(snapshot(state, source_id=f"s{i}") for i, state in enumerate(states))
    result = assess(command, now(), RADIUS, hazard=None, snapshots=snapshots, hazard_check_failed=hazard_check_failed)
    assert result.status != "no_known_hazards"


# 10. Disabled or failing live observations


@pytest.mark.parametrize("source", ["geolocation", "manual"])
def test_disabled_live_fires_never_report_no_known_hazards(client_for, monkeypatch, source):
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "0")
    result = post(client_for(), body(source)).json()
    assert (result["status"], result["reason"]) == ("unavailable", "live_observations_disabled")
    assert result["observation_data"] is None


def test_invalid_live_fire_setting_is_rejected(client_for, monkeypatch):
    monkeypatch.setenv("WHICH_WAY_LIVE_FIRES", "yes")
    with pytest.raises(ValueError):
        client_for()


@pytest.mark.parametrize("radius", ["999", "100001", "nan"])
def test_invalid_search_radius_is_rejected(client_for, monkeypatch, radius):
    monkeypatch.setenv("WHICH_WAY_LOCATION_SEARCH_RADIUS_M", radius)
    with pytest.raises(ValueError):
        client_for(FakeProvider())


def test_configured_search_radius_is_used(client_for, monkeypatch):
    monkeypatch.setenv("WHICH_WAY_LOCATION_SEARCH_RADIUS_M", "5000")
    result = assessed(client_for, snapshot(hotspots=[hotspot(6000)]), source="manual")
    assert result["search_radius_m"] == 5000
    assert_unverified(result)


def test_unexpected_provider_exception_is_an_explicit_failure(client_for, check_openapi):
    client = client_for(FakeProvider(error=RuntimeError("bug")))
    response = post(client, body())
    assert response.status_code == 200
    check_openapi(client, response, "/api/location/assessment", "assessLocation")
    result = response.json()
    assert (result["status"], result["reason"]) == ("unavailable", "assessment_failed")
    assert result["observation_count"] == 0 and result["incident_id"] is None


# 11-12. Forecast hazard matching


def frame(offset_s, valid_at, ring):
    return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": {"offset_s": offset_s, "valid_at": valid_at}}


def square(west, south, size):
    return [[west, south], [west + size, south], [west + size, south + size], [west, south + size], [west, south]]


HAZARD = {"type": "FeatureCollection", "features": [
    frame(1800, "2026-11-28T12:30:00Z", square(30.50, 50.40, 0.05)),
    frame(900, "2026-11-28T12:15:00Z", square(30.52, 50.42, 0.02)),
    frame(0, "2026-11-28T12:00:00Z", square(31.50, 50.40, 0.01)),
    {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [square(30.0, 50.0, 1.0)]},
     "properties": {"role": "uncertainty"}},
]}


@pytest.mark.parametrize(("lon", "lat", "buffer_m", "expected"), [
    (30.53, 50.43, 0, "2026-11-28T12:15:00+00:00"),
    (30.51, 50.41, 0, "2026-11-28T12:30:00+00:00"),
    (30.51, 50.41, 1500, "2026-11-28T12:15:00+00:00"),
    (30.49, 50.41, 0, None),
    (30.49, 50.41, 1000, "2026-11-28T12:30:00+00:00"),
    (30.48, 50.41, 1000, None),
    (31.505, 50.405, 0, "2026-11-28T12:00:00+00:00"),
    (30.40, 50.20, 5000, None),
])
def test_hazard_onset_uses_earliest_intersecting_frame(lon, lat, buffer_m, expected):
    onset = hazard_onset(HAZARD, lon, lat, buffer_m)
    assert (onset.isoformat() if onset else None) == expected


def test_hazard_onset_handles_empty_collections():
    assert hazard_onset({"type": "FeatureCollection", "features": []}, LON, LAT, 100) is None
    assert hazard_onset({}, LON, LAT, 100) is None


def test_active_hazard_takes_precedence_and_keeps_observations():
    command = LocationAssessmentRequest.model_validate(body("manual"))
    moment = now()
    match = HazardMatch("incident_x", "forecast_x", moment + timedelta(minutes=20))
    result = assess(command, moment, RADIUS, hazard=match, snapshots=(snapshot("failed"),))
    assert (result.status, result.incident_id, result.forecast_id) == ("active_hazard", "incident_x", "forecast_x")
    assert result.first_hazard_at == match.first_hazard_at
    outside = LocationAssessmentRequest.model_validate(body("manual", lon=-100.0, lat=40.0))
    assert position_problem(outside, moment) == "outside_coverage"


@pytest.mark.parametrize(("source", "changes", "snapshots", "status", "reason"), [
    ("manual", {}, (snapshot(hotspots=[hotspot(1000)]),), "nearby_observations", None),
    ("geolocation", {}, (snapshot(hotspots=[hotspot(1000)]),), "nearby_observations", None),
    ("geolocation", {"accuracy_m": 9000.0}, (snapshot(hotspots=[hotspot(1000)]),), "nearby_observations", None),
    ("manual", {}, (snapshot(),), "unavailable", "assessment_failed"),
    ("manual", {}, (snapshot("stale"), snapshot("failed")), "unavailable", "assessment_failed"),
    ("manual", {}, None, "unavailable", "assessment_failed"),
    ("geolocation", {}, (snapshot(),), "unavailable", "assessment_failed"),
    ("geolocation", {"accuracy_m": 9000.0}, (snapshot(),), "insufficient_coverage", "position_too_uncertain"),
    ("geolocation", {"observed_at": None}, (snapshot(),), "insufficient_coverage", "position_stale"),
    ("manual", {"lon": -100.0, "lat": 40.0}, None, "insufficient_coverage", "outside_coverage"),
])
def test_failed_hazard_check_never_reports_no_known_hazards(source, changes, snapshots, status, reason):
    command = LocationAssessmentRequest.model_validate(body(source, **changes))
    result = assess(command, now(), RADIUS, hazard=None, snapshots=snapshots, hazard_check_failed=True)
    assert (result.status, result.reason) == (status, reason)


def test_hazard_match_wins_even_when_another_hazard_check_failed():
    command = LocationAssessmentRequest.model_validate(body("manual"))
    match = HazardMatch("incident_x", "forecast_x", now())
    result = assess(command, now(), RADIUS, hazard=match, snapshots=(snapshot(),), hazard_check_failed=True)
    assert (result.status, result.incident_id) == ("active_hazard", "incident_x")


def published_hazard(public, forecast_id):
    folder = public / "forecasts" / forecast_id
    manifest = json.loads((folder / "manifest.json").read_bytes())
    layer = next(item for item in manifest["layers"] if item["role"] == "hazard_forecast")
    collection = json.loads((folder / layer["url"].rsplit("/", 1)[-1]).read_bytes())
    frames = sorted((item for item in collection["features"] if item["properties"].get("offset_s") is not None),
                    key=lambda item: item["properties"]["offset_s"])
    first = next(item for item in frames if not shape(item["geometry"]).is_empty)
    point = shape(first["geometry"]).representative_point()
    return manifest, (point.x, point.y), first["properties"]["valid_at"]


def completed_demo(tmp_path, terminal, monkeypatch, scenes, provider):
    monkeypatch.setattr(main, "load_scenarios", lambda _: scenes)
    public = tmp_path / "public"
    client = TestClient(main.create_app(tmp_path / "private", artifacts=public, fire_provider=provider))
    client.__enter__()
    incident_id = incident(client)
    completed = submit(client, incident_id, terminal).json()
    assert completed["status"] == "completed", completed
    return client, incident_id, completed["forecast_id"], public


def test_synthetic_demo_forecast_is_never_an_active_hazard(tmp_path, terminal, monkeypatch):
    demo = load_demo()
    assert demo.inputs.scenario_type == "synthetic"
    client, _, forecast_id, public = completed_demo(tmp_path, terminal, monkeypatch, {demo.inputs.scenario_id: demo},
                                                   FakeProvider(snapshot()))
    try:
        _, (lon, lat), _ = published_hazard(public, forecast_id)
        result = post(client, body("manual", lon=lon, lat=lat)).json()
        assert_unverified(result)
        assert result["incident_id"] is None and result["forecast_id"] is None and result["first_hazard_at"] is None
    finally:
        client.__exit__(None, None, None)


def test_current_incident_forecast_is_an_active_hazard(tmp_path, terminal, monkeypatch, check_openapi):
    demo = load_demo()
    scenes = {demo.inputs.scenario_id: demo}
    client, incident_id, forecast_id, public = completed_demo(tmp_path, terminal, monkeypatch, scenes,
                                                             FakeProvider(snapshot("failed")))
    try:
        manifest, (lon, lat), valid_at = published_hazard(public, forecast_id)
        # The forecast ran on the synthetic demo; relabel the scenario as current only for matching.
        scenes[demo.inputs.scenario_id] = demo.model_copy(
            update={"inputs": demo.inputs.model_copy(update={"scenario_type": "current"})})
        reference = datetime.fromisoformat(manifest["forecast_reference_time"].replace("Z", "+00:00"))

        class FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return reference + timedelta(minutes=10)

        monkeypatch.setattr(main, "datetime", FrozenDatetime)
        command = body("manual", lon=lon, lat=lat)
        response = post(client, command)
        check_openapi(client, response, "/api/location/assessment", "assessLocation", request=command)
        result = response.json()
        assert result["status"] == "active_hazard", result
        assert (result["incident_id"], result["forecast_id"]) == (incident_id, forecast_id)
        assert result["first_hazard_at"] == valid_at.replace("+00:00", "Z")
        far = post(client, body("manual", lon=lon + 0.5, lat=lat)).json()
        assert far["status"] == "unavailable" and far["incident_id"] is None

        class LateDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return reference + timedelta(seconds=manifest["forecast_horizon_s"] + 60)

        monkeypatch.setattr(main, "datetime", LateDatetime)
        expired = post(client, body("manual", lon=lon, lat=lat)).json()
        assert expired["status"] != "active_hazard" and expired["incident_id"] is None
    finally:
        client.__exit__(None, None, None)


@pytest.fixture
def current_incidents(tmp_path, terminal, monkeypatch):
    """Completed forecasts for current incidents, with the app clock frozen 10 minutes after the forecast start."""
    clients = []

    def make(count=1, provider=None):
        demo = load_demo()
        scenes = {demo.inputs.scenario_id: demo}
        provider = provider or FakeProvider(snapshot())
        client, incident_id, forecast_id, public = completed_demo(tmp_path, terminal, monkeypatch, scenes, provider)
        clients.append(client)
        pairs = [(incident_id, forecast_id)]
        for _ in range(count - 1):
            other = incident(client)
            completed = submit(client, other, terminal).json()
            assert completed["status"] == "completed", completed
            pairs.append((other, completed["forecast_id"]))
        manifest, point, valid_at = published_hazard(public, forecast_id)
        scenes[demo.inputs.scenario_id] = demo.model_copy(
            update={"inputs": demo.inputs.model_copy(update={"scenario_type": "current"})})
        reference = datetime.fromisoformat(manifest["forecast_reference_time"].replace("Z", "+00:00"))
        frozen = reference + timedelta(minutes=10)

        class FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen

        monkeypatch.setattr(main, "datetime", FrozenDatetime)
        folder = public / "forecasts" / forecast_id
        layer = next(item for item in manifest["layers"] if item["role"] == "hazard_forecast")
        collection = json.loads((folder / layer["url"].rsplit("/", 1)[-1]).read_bytes())
        return {"client": client, "pairs": pairs, "point": point, "valid_at": valid_at, "now": frozen,
                "provider": provider, "public": public, "collection": collection, "folder": folder, "layer": layer}

    yield make
    for client in clients:
        client.__exit__(None, None, None)


def freeze_main_clock(monkeypatch, moment):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    monkeypatch.setattr(main, "datetime", Frozen)


@pytest.mark.parametrize(("offset", "active"), [
    (-timedelta(hours=1), False),
    (-timedelta(seconds=1), False),
    (timedelta(0), True),
    (timedelta(minutes=10), True),
    ("horizon", True),
    ("after", False),
])
def test_current_forecast_is_used_only_inside_its_interval(current_incidents, monkeypatch, offset, active):
    setup = current_incidents()
    manifest = json.loads((setup["folder"] / "manifest.json").read_bytes())
    reference = datetime.fromisoformat(manifest["forecast_reference_time"].replace("Z", "+00:00"))
    assert reference == setup["now"] - timedelta(minutes=10)
    horizon = timedelta(seconds=manifest["forecast_horizon_s"])
    delta = {"horizon": horizon, "after": horizon + timedelta(seconds=1)}.get(offset, offset)
    freeze_main_clock(monkeypatch, reference + delta)
    lon, lat = setup["point"]
    result = post(setup["client"], body("manual", lon=lon, lat=lat)).json()
    if active:
        assert result["status"] == "active_hazard", result
        assert (result["incident_id"], result["forecast_id"]) == setup["pairs"][0]
    else:
        assert result["status"] != "active_hazard" and result["incident_id"] is None, result
        assert (result["status"], result["reason"]) == ("insufficient_coverage", "coverage_unverified")


def frozen_geolocation(setup, lon, lat, **changes):
    return {"position": {"type": "Point", "coordinates": [lon, lat]}, "source": "geolocation", "accuracy_m": 30.0,
            "observed_at": iso(setup["now"] - timedelta(seconds=20))} | changes


@pytest.mark.parametrize("source", ["geolocation", "manual"])
def test_coarse_accuracy_cannot_match_a_distant_hazard(current_incidents, source):
    setup = current_incidents()
    lon, lat = setup["point"]
    far_lon, far_lat, _ = GEOD.fwd(lon, lat, 90.0, 100_000.0)
    assert contains_point(far_lon, far_lat)
    # Uncapped, the 200 km uncertainty would reach the hazard; capped at 5 km it does not.
    assert hazard_onset(setup["collection"], far_lon, far_lat, 200_000.0) is not None
    assert hazard_onset(setup["collection"], far_lon, far_lat, MAX_ACCURACY_M) is None
    command = frozen_geolocation(setup, far_lon, far_lat, accuracy_m=200_000.0)
    if source == "manual":
        command = {key: command[key] for key in ("position", "accuracy_m")} | {"source": "manual"}
    result = post(setup["client"], command).json()
    assert result["status"] != "active_hazard" and result["incident_id"] is None, result
    assert result["effective_search_radius_m"] == RADIUS + MAX_ACCURACY_M
    if source == "geolocation":
        assert (result["status"], result["reason"]) == ("insufficient_coverage", "position_too_uncertain")
    else:
        assert_unverified(result)
    # A good fix at the hazard itself still matches.
    near = post(setup["client"], frozen_geolocation(setup, lon, lat)).json()
    assert near["status"] == "active_hazard", near


def contains_point(lon, lat):
    west, south, east, north = SERVICE_BOUNDS
    return west <= lon <= east and south <= lat <= north


def raising_hazard_onset(fail_calls):
    """Raise on the given call numbers (1-based), delegating otherwise. The message carries coordinates on purpose."""
    calls = []

    def fake(collection, lon, lat, buffer_m):
        calls.append(len(calls) + 1)
        if calls[-1] in fail_calls:
            raise KeyError(f"damaged at {lon} {lat}")
        return hazard_onset(collection, lon, lat, buffer_m)

    return fake, calls


@pytest.mark.parametrize("source", ["geolocation", "manual"])
def test_damaged_current_forecast_without_nearby_hotspots_is_assessment_failed(
        current_incidents, monkeypatch, caplog, source):
    setup = current_incidents()
    fake, calls = raising_hazard_onset({1, 2, 3})
    monkeypatch.setattr(main, "hazard_onset", fake)
    lon, lat = at(60_000)  # no hazard and no hotspots near this position; FIRMS is current
    command = frozen_geolocation(setup, lon, lat) if source == "geolocation" else body("manual", lon=lon, lat=lat)
    caplog.set_level(logging.DEBUG)
    result = post(setup["client"], command).json()
    assert calls == [1]
    assert (result["status"], result["reason"]) == ("unavailable", "assessment_failed"), result
    assert result["observation_data"] is not None  # the live data was still retrieved
    warnings = [record for record in caplog.records if "Hazard check skipped" in record.getMessage()]
    assert len(warnings) == 1 and warnings[0].levelno == logging.WARNING
    assert warnings[0].getMessage().endswith("KeyError")
    for value in (lon, lat):
        assert str(value) not in caplog.text and f"{value:.4f}" not in caplog.text and f"{value:.2f}" not in caplog.text


def test_damaged_current_forecast_still_shows_nearby_hotspots(current_incidents, monkeypatch):
    setup = current_incidents()
    monkeypatch.setattr(main, "hazard_onset", raising_hazard_onset({1})[0])
    lon, lat = at(60_000)
    spot_lon, spot_lat, _ = GEOD.fwd(lon, lat, 10.0, 800.0)
    spot = Hotspot("firms_viirs_noaa20_nrt", spot_lon, spot_lat, setup["now"] - timedelta(hours=1), "high", 9.0)
    updated = setup["now"] - timedelta(minutes=30)
    setup["provider"].value = (SourceSnapshot("firms_viirs_noaa20_nrt", "Test", "current", updated, setup["now"], (spot,)),)
    result = post(setup["client"], frozen_geolocation(setup, lon, lat)).json()
    assert (result["status"], result["reason"]) == ("nearby_observations", None), result
    assert result["observation_count"] == 1 and result["incident_id"] is None


@pytest.mark.parametrize(("changes", "reason"), [
    ({"accuracy_m": 9000.0}, "position_too_uncertain"), ({"observed_at": None}, "position_stale"),
])
def test_damaged_current_forecast_with_poor_position_is_insufficient_coverage(
        current_incidents, monkeypatch, changes, reason):
    setup = current_incidents()
    monkeypatch.setattr(main, "hazard_onset", raising_hazard_onset({1})[0])
    lon, lat = at(60_000)
    result = post(setup["client"], frozen_geolocation(setup, lon, lat, **changes)).json()
    assert (result["status"], result["reason"]) == ("insufficient_coverage", reason), result


@pytest.mark.parametrize("failing_call", [1, 2])
def test_healthy_current_incident_still_matches_when_another_is_damaged(current_incidents, monkeypatch, failing_call):
    setup = current_incidents(count=2)
    fake, calls = raising_hazard_onset({failing_call})
    monkeypatch.setattr(main, "hazard_onset", fake)
    lon, lat = setup["point"]
    result = post(setup["client"], frozen_geolocation(setup, lon, lat)).json()
    assert result["status"] == "active_hazard", result
    assert (result["incident_id"], result["forecast_id"]) in setup["pairs"]
    assert result["first_hazard_at"] == setup["valid_at"].replace("+00:00", "Z")
    # Incidents are checked newest first; the match stops the loop.
    assert calls == ([1, 2] if failing_call == 1 else [1])


def test_damaged_manifest_is_assessment_failed_not_no_known_hazards(current_incidents, monkeypatch):
    """A manifest missing a key raises inside the per-incident check, which the endpoint must not read as no hazard."""
    setup = current_incidents()
    real_loads = json.loads

    def loads(data, *args, **kwargs):
        value = real_loads(data, *args, **kwargs)
        if isinstance(value, dict) and "forecast_horizon_s" in value:
            value = {key: item for key, item in value.items() if key != "forecast_horizon_s"}
        return value

    monkeypatch.setattr(main.json, "loads", loads)
    lon, lat = at(60_000)
    result = post(setup["client"], body("manual", lon=lon, lat=lat)).json()
    assert (result["status"], result["reason"]) == ("unavailable", "assessment_failed"), result


def test_corrupt_published_hazard_layer_is_never_an_active_hazard(current_incidents):
    """The integrity check rejects the tampered forecast before matching, so the request still succeeds."""
    setup = current_incidents()
    (setup["folder"] / setup["layer"]["url"].rsplit("/", 1)[-1]).write_bytes(b"{not json")
    lon, lat = setup["point"]
    response = post(setup["client"], body("manual", lon=lon, lat=lat))
    assert response.status_code == 200
    assert response.json()["status"] != "active_hazard" and response.json()["incident_id"] is None


# 14. Privacy


def test_response_and_logs_do_not_contain_the_position(client_for, caplog):
    caplog.set_level(logging.DEBUG)
    for provider in (FakeProvider(snapshot(hotspots=[hotspot(800, azimuth=45)])), FakeProvider(error=RuntimeError("bug")),
                     firms(URLError("down"))):
        response = post(client_for(provider), body())
        assert response.status_code == 200
        for value in (LON, LAT):
            assert str(value) not in response.text and f"{value:.4f}" not in response.text
    for value in (LON, LAT):
        assert str(value) not in caplog.text and f"{value:.4f}" not in caplog.text
