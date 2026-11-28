"""NASA FIRMS adapter tests. All coordinates are synthetic test data; no test performs network I/O."""

import socket
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

from app import live_fires
from app.live_fires import (
    FEEDS, REGIONS, Download, FirmsProvider, Hotspot, ProviderDataError, http_fetch, parse_firms_csv,
)


NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
HEADER = "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Tests must not perform network I/O")
    monkeypatch.setattr(live_fires, "urlopen", refuse)


def row(lat=50.40, lon=30.50, when=NOW - timedelta(hours=1), confidence="nominal", frp="12.5", time=None):
    hhmm = time if time is not None else when.strftime("%H%M")
    return f"{lat},{lon},330.1,0.4,0.4,{when:%Y-%m-%d},{hhmm},N,{confidence},2.0NRT,290.2,{frp},D"


def csv(*rows: str) -> bytes:
    return "\n".join((HEADER, *rows)).encode()


class FakeFetch:
    """Serve one Download (or exception) per URL fragment, for example "J1_VIIRS_C2_Europe"."""

    def __init__(self, default=None, **by_key):
        self.default = default if default is not None else Download(csv(), NOW - timedelta(minutes=30))
        self.by_key = by_key
        self.calls: list[tuple[str, float]] = []

    def __call__(self, url, timeout_s):
        self.calls.append((url, timeout_s))
        result = next((value for key, value in self.by_key.items() if key in url), self.default)
        if isinstance(result, BaseException):
            raise result
        return result


def provider(fetch, **options):
    return FirmsProvider(fetch, clock=lambda: NOW, **options)


def test_parses_utc_rows_and_counts_rejects():
    body = csv(
        row(), row(lat=50.41, when=NOW - timedelta(hours=2), confidence="h", frp=""), row(time="5", frp="-1"),
        row(lat="abc"), row(lat=95), row(lon="nan"), row(time="12:30"), row(time="12345"), row(confidence="85"),
        "50.4,30.5,330,0.4,0.4,2026-13-01,1200,N,nominal,2.0NRT,290,1,D",
        row(when=NOW + timedelta(minutes=30)),
    )
    hotspots, rejected = parse_firms_csv("src", body, NOW)
    assert rejected == 8
    assert hotspots[0] == Hotspot("src", 30.50, 50.40, NOW - timedelta(hours=1), "nominal", 12.5)
    assert hotspots[1].confidence == "high" and hotspots[1].frp_mw is None
    assert hotspots[2].observed_at == NOW.replace(hour=0, minute=5) and hotspots[2].frp_mw is None
    assert all(item.observed_at.tzinfo is UTC for item in hotspots)


def test_accepts_bom_and_rows_within_future_tolerance():
    hotspots, rejected = parse_firms_csv("src", b"\xef\xbb\xbf" + csv(row(when=NOW + timedelta(minutes=5))), NOW)
    assert len(hotspots) == 1 and rejected == 0


def test_header_only_file_is_empty_not_an_error():
    assert parse_firms_csv("src", csv(), NOW) == ((), 0)


@pytest.mark.parametrize("body", [b"", b"latitude,longitude,acq_date\n50,30,2026-11-28", b"\xff\xfe\x00garbage"])
def test_rejects_empty_or_malformed_files(body):
    with pytest.raises(ProviderDataError):
        parse_firms_csv("src", body, NOW)


def test_all_sources_current_with_fresh_files_and_deduplicated_hotspots():
    fetch = FakeFetch(Download(csv(row()), NOW - timedelta(minutes=50)))
    snapshots = provider(fetch, timeout_s=3.0).snapshots()
    assert [item.source_id for item in snapshots] == [feed.source_id for feed in FEEDS]
    assert len(fetch.calls) == len(FEEDS) * len(REGIONS)
    assert all(timeout == 3.0 and url.startswith(live_fires.FIRMS_FILES) for url, timeout in fetch.calls)
    for snapshot in snapshots:
        assert snapshot.state == "current" and snapshot.updated_at == NOW - timedelta(minutes=50)
        assert snapshot.retrieved_at == NOW
        # The same detection appears in both regional files and is reported once.
        assert len(snapshot.hotspots) == 1 and snapshot.hotspots[0].source_id == snapshot.source_id


def test_source_updated_at_is_oldest_region_and_rejected_rows_are_summed():
    fetch = FakeFetch(
        Download(csv(row(), row(lat="bad")), NOW - timedelta(minutes=10)),
        J1_VIIRS_C2_Russia_Asia=Download(csv(row(lat="bad"), row(lon=999)), NOW - timedelta(hours=2)),
    )
    noaa20, noaa21 = provider(fetch).snapshots()
    assert noaa20.state == "current" and noaa20.updated_at == NOW - timedelta(hours=2) and noaa20.rejected_rows == 3
    assert noaa21.updated_at == NOW - timedelta(minutes=10) and noaa21.rejected_rows == 2


@pytest.mark.parametrize("modified", [NOW - timedelta(hours=3, minutes=1), NOW + timedelta(minutes=11), None])
def test_old_future_or_missing_modification_time_makes_sources_stale(modified):
    snapshots = provider(FakeFetch(Download(csv(row()), modified))).snapshots()
    for snapshot in snapshots:
        assert snapshot.state == "stale" and snapshot.updated_at == modified and len(snapshot.hotspots) == 1


def test_missing_modification_time_in_one_region_makes_that_satellite_stale():
    noaa20, noaa21 = provider(FakeFetch(J1_VIIRS_C2_Europe=Download(csv(row()), None))).snapshots()
    assert (noaa20.state, noaa20.updated_at) == ("stale", None)
    assert noaa21.state == "current"


@pytest.mark.parametrize("error", [
    HTTPError("https://firms.invalid", 500, "Server Error", None, None),
    URLError("unreachable"), TimeoutError("timed out"), socket.timeout("timed out"), ConnectionResetError(),
    ProviderDataError("too large"),
])
def test_one_failing_region_fails_only_that_satellite(error, caplog):
    fetch = FakeFetch(Download(csv(row()), NOW), J1_VIIRS_C2_Russia_Asia=error)
    noaa20, noaa21 = provider(fetch).snapshots()
    assert (noaa20.state, noaa20.hotspots, noaa20.updated_at) == ("failed", (), None)
    assert noaa21.state == "current" and len(noaa21.hotspots) == 1
    assert "30.5" not in caplog.text and "50.4" not in caplog.text


@pytest.mark.parametrize("body", [b"", b"latitude,longitude\n1,2"])
def test_empty_or_columnless_body_fails_the_source(body):
    snapshots = provider(FakeFetch(Download(body, NOW))).snapshots()
    assert {item.state for item in snapshots} == {"failed"}


def test_unexpected_fetch_errors_propagate_to_the_caller():
    with pytest.raises(RuntimeError):
        provider(FakeFetch(RuntimeError("bug"))).snapshots()


@pytest.fixture
def ticks(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(live_fires, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    return clock


@pytest.mark.parametrize(("error", "ttl"), [(None, live_fires.CACHE_TTL_S), (URLError("down"), live_fires.FAILURE_TTL_S)])
def test_cache_keeps_results_for_ttl_and_failures_only_briefly(ticks, error, ttl):
    fetch = FakeFetch(error) if error else FakeFetch()
    source = provider(fetch)
    first = source.snapshots()
    calls = len(fetch.calls)
    ticks[0] += ttl - 1
    assert source.snapshots() is first and len(fetch.calls) == calls
    ticks[0] += 2
    source.snapshots()
    assert len(fetch.calls) == 2 * calls


def test_cache_ttl_values():
    assert live_fires.CACHE_TTL_S == 600 and live_fires.FAILURE_TTL_S == 60
    assert live_fires.STALE_AFTER == timedelta(hours=3)


class FakeResponse:
    def __init__(self, body, headers):
        self.body, self.headers = body, headers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit):
        return self.body[:limit]


@pytest.mark.parametrize(("header", "expected"), [
    (format_datetime(NOW - timedelta(minutes=20), usegmt=True), NOW - timedelta(minutes=20)),
    ("not a date", None),
    (None, None),
])
def test_http_fetch_parses_last_modified(monkeypatch, header, expected):
    seen = {}

    def fake_urlopen(request, timeout):
        seen.update(url=request.full_url, timeout=timeout)
        return FakeResponse(csv(), {"Last-Modified": header} if header else {})

    monkeypatch.setattr(live_fires, "urlopen", fake_urlopen)
    result = http_fetch("https://firms.invalid/file.csv", 4.0)
    assert result == Download(csv(), expected)
    assert seen == {"url": "https://firms.invalid/file.csv", "timeout": 4.0}


def test_http_fetch_rejects_oversized_files(monkeypatch):
    big = b"x" * (live_fires.MAX_FILE_BYTES + 10)
    monkeypatch.setattr(live_fires, "urlopen", lambda request, timeout: FakeResponse(big, {}))
    with pytest.raises(ProviderDataError):
        http_fetch("https://firms.invalid/file.csv", 1.0)
