"""NASA FIRMS adapter tests. All coordinates are synthetic test data; no test performs network I/O."""

import io
import socket
import threading
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from http.client import IncompleteRead, RemoteDisconnected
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
    ProviderDataError("too large"), IncompleteRead(b"partial", 100), RemoteDisconnected("closed"),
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


@pytest.mark.parametrize(("fetch_factory", "ttl"), [
    (lambda: FakeFetch(), live_fires.CACHE_TTL_S),
    (lambda: FakeFetch(URLError("down")), live_fires.FAILURE_TTL_S),
    # One failed satellite is enough for the short failure TTL, so a recovered source is retried soon.
    (lambda: FakeFetch(J1_VIIRS_C2_Europe=URLError("down")), live_fires.FAILURE_TTL_S),
    # Stale (not failed) sources keep the normal TTL.
    (lambda: FakeFetch(Download(csv(), None)), live_fires.CACHE_TTL_S),
])
def test_cache_keeps_results_for_ttl_and_failures_only_briefly(ticks, fetch_factory, ttl):
    fetch = fetch_factory()
    source = provider(fetch)
    first = source.snapshots()
    calls = len(fetch.calls)
    ticks[0] += ttl - 1
    assert source.snapshots() == first and len(fetch.calls) == calls
    ticks[0] += 2
    source.snapshots()
    assert len(fetch.calls) == 2 * calls


def test_partial_failure_result_is_cached_with_failed_and_current_sources(ticks):
    fetch = FakeFetch(Download(csv(row()), NOW), J2_VIIRS_C2_Europe=IncompleteRead(b"x", 10))
    source = provider(fetch)
    noaa20, noaa21 = source.snapshots()
    assert (noaa20.state, noaa21.state) == ("current", "failed")
    calls = len(fetch.calls)
    ticks[0] += live_fires.FAILURE_TTL_S - 1
    assert source.snapshots() == (noaa20, noaa21) and len(fetch.calls) == calls


def test_busy_refresh_serves_a_recent_expired_cache_without_waiting(ticks):
    fetch = FakeFetch()
    source = provider(fetch)
    value = source.snapshots()
    calls = len(fetch.calls)
    ticks[0] += live_fires.CACHE_TTL_S + 10  # expired, but younger than STALE_SERVE_S
    assert live_fires.CACHE_TTL_S + 10 < live_fires.STALE_SERVE_S
    assert source._lock.acquire(blocking=False)
    try:
        assert source.snapshots() == value
        assert len(fetch.calls) == calls
    finally:
        source._lock.release()


def test_busy_refresh_without_recent_cache_gives_failed_sources_after_lock_wait(ticks, monkeypatch):
    monkeypatch.setattr(live_fires, "LOCK_WAIT_S", 0.05)
    fetch = FakeFetch()
    source = provider(fetch)
    source.snapshots()
    calls = len(fetch.calls)
    ticks[0] += live_fires.STALE_SERVE_S + 1  # cache too old to serve
    assert source._lock.acquire(blocking=False)
    try:
        result = source.snapshots()
    finally:
        source._lock.release()
    assert len(fetch.calls) == calls
    assert [item.source_id for item in result] == [feed.source_id for feed in FEEDS]
    assert all((item.state, item.hotspots, item.updated_at, item.retrieved_at) == ("failed", (), None, NOW)
               for item in result)


def test_busy_refresh_with_no_cache_at_all_gives_failed_sources(monkeypatch):
    monkeypatch.setattr(live_fires, "LOCK_WAIT_S", 0.05)
    fetch = FakeFetch()
    source = provider(fetch)
    assert source._lock.acquire(blocking=False)
    try:
        result = source.snapshots()
    finally:
        source._lock.release()
    assert fetch.calls == []
    assert {item.state for item in result} == {"failed"} and len(result) == len(FEEDS)
    # The unavailable result is not cached: the next caller refreshes.
    assert {item.state for item in source.snapshots()} == {"current"} and fetch.calls


def test_waiting_caller_reuses_the_result_of_the_refresh_it_waited_for():
    started, release = threading.Event(), threading.Event()
    calls = []

    def slow_fetch(url, timeout_s):
        calls.append(url)
        started.set()
        assert release.wait(5)
        return Download(csv(row()), NOW - timedelta(minutes=5))

    source = provider(slow_fetch)
    results = {}
    first = threading.Thread(target=lambda: results.setdefault("first", source.snapshots()))
    first.start()
    assert started.wait(5)
    second = threading.Thread(target=lambda: results.setdefault("second", source.snapshots()))
    second.start()
    second.join(0.1)
    assert second.is_alive()  # no cache yet, so it waits for the lock
    release.set()
    first.join(5)
    second.join(5)
    assert results["first"] == results["second"]
    assert len(calls) == len(FEEDS) * len(REGIONS)


class Clock:
    def __init__(self, value=NOW):
        self.value = value

    def __call__(self):
        return self.value


@pytest.mark.parametrize(("advance", "state"), [
    (timedelta(minutes=5), "current"),
    (live_fires.STALE_AFTER - timedelta(minutes=30) - timedelta(seconds=1), "current"),
    (live_fires.STALE_AFTER - timedelta(minutes=30) + timedelta(seconds=1), "stale"),
    (timedelta(hours=6), "stale"),
])
def test_cached_current_source_turns_stale_at_serving_time_without_refetching(ticks, advance, state):
    """The wall clock passes STALE_AFTER while the monotonic cache TTL has not expired."""
    clock = Clock()
    fetch = FakeFetch(Download(csv(row()), NOW - timedelta(minutes=30)))
    source = FirmsProvider(fetch, clock=clock)
    first = source.snapshots()
    assert {item.state for item in first} == {"current"}
    calls = len(fetch.calls)
    clock.value = NOW + advance
    ticks[0] += 1  # far below CACHE_TTL_S
    second = source.snapshots()
    assert len(fetch.calls) == calls
    assert {item.state for item in second} == {state}
    for before, after in zip(first, second, strict=True):
        # Only the state changes; the cached data and timestamps are kept as they were retrieved.
        assert (after.updated_at, after.retrieved_at, after.hotspots, after.rejected_rows) == (
            before.updated_at, before.retrieved_at, before.hotspots, before.rejected_rows)
    assert source._cache[1] == first  # the cache itself is not rewritten


def test_serving_time_clock_behind_the_file_time_makes_sources_stale(ticks):
    clock = Clock()
    source = FirmsProvider(FakeFetch(Download(csv(row()), NOW - timedelta(minutes=1))), clock=clock)
    assert {item.state for item in source.snapshots()} == {"current"}
    clock.value = NOW - live_fires.FUTURE_TOLERANCE - timedelta(minutes=2)
    assert {item.state for item in source.snapshots()} == {"stale"}


def test_serving_time_recheck_keeps_failed_and_stale_states(ticks):
    clock = Clock()
    fetch = FakeFetch(J1_VIIRS_C2_Europe=URLError("down"), J2_VIIRS_C2_Europe=Download(csv(row()), None))
    source = FirmsProvider(fetch, clock=clock)
    assert [item.state for item in source.snapshots()] == ["failed", "stale"]
    clock.value = NOW + timedelta(hours=6)
    assert [item.state for item in source.snapshots()] == ["failed", "stale"]


def test_fresh_helper_bounds():
    fresh = live_fires._fresh
    assert fresh(NOW, NOW) and fresh(NOW - live_fires.STALE_AFTER, NOW)
    assert not fresh(NOW - live_fires.STALE_AFTER - timedelta(seconds=1), NOW)
    assert fresh(NOW + live_fires.FUTURE_TOLERANCE, NOW)
    assert not fresh(NOW + live_fires.FUTURE_TOLERANCE + timedelta(seconds=1), NOW)
    assert not fresh(None, NOW)


def test_cache_ttl_values():
    assert live_fires.CACHE_TTL_S == 600 and live_fires.FAILURE_TTL_S == 60
    assert live_fires.STALE_AFTER == timedelta(hours=3)


class FakeResponse:
    """A stateful response: read() consumes the body and returns b"" at the end."""

    def __init__(self, body, headers, on_read=None):
        self.stream, self.headers, self.on_read = io.BytesIO(body), headers, on_read
        self.reads: list[int] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit):
        self.reads.append(limit)
        if self.on_read is not None:
            self.on_read()
        return self.stream.read(limit)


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


def test_http_fetch_assembles_a_multi_chunk_body(monkeypatch):
    payload = bytes(range(256)) * ((3 * live_fires.READ_CHUNK_BYTES) // 256) + b"tail!"
    response = FakeResponse(payload, {})
    monkeypatch.setattr(live_fires, "urlopen", lambda request, timeout: response)
    result = http_fetch("https://firms.invalid/file.csv", 1.0)
    assert result.body == payload and result.last_modified is None
    assert len(response.reads) == 5  # 3 full chunks, the tail, and the final empty read
    assert set(response.reads) == {live_fires.READ_CHUNK_BYTES}


def test_http_fetch_accepts_a_file_at_the_size_limit(monkeypatch):
    payload = b"x" * live_fires.MAX_FILE_BYTES
    monkeypatch.setattr(live_fires, "urlopen", lambda request, timeout: FakeResponse(payload, {}))
    assert len(http_fetch("https://firms.invalid/file.csv", 1.0).body) == live_fires.MAX_FILE_BYTES


def test_http_fetch_raises_timeout_past_the_overall_deadline(ticks, monkeypatch):
    payload = b"y" * (10 * live_fires.READ_CHUNK_BYTES)

    def slow():
        ticks[0] += 3.0  # each chunk arrives within the socket timeout, but the total keeps growing

    response = FakeResponse(payload, {}, on_read=slow)
    monkeypatch.setattr(live_fires, "urlopen", lambda request, timeout: response)
    with pytest.raises(TimeoutError):
        http_fetch("https://firms.invalid/file.csv", 4.0, deadline_s=10.0)
    assert len(response.reads) == 4  # 3 s, 6 s and 9 s are within the deadline; 12 s is not


def test_slow_download_becomes_a_failed_source_not_an_exception(monkeypatch, caplog):
    """Real http_fetch behind FirmsProvider. Only the NOAA-21 Europe file is slow; each thread has its own clock."""
    local = threading.local()
    monkeypatch.setattr(live_fires, "time", SimpleNamespace(monotonic=lambda: getattr(local, "now", 0.0)))

    def slow():
        local.now = getattr(local, "now", 0.0) + live_fires.DOWNLOAD_DEADLINE_S

    modified = format_datetime(NOW - timedelta(minutes=15), usegmt=True)

    def fake_urlopen(request, timeout):
        payload = csv(row()) + b"\n" + b" " * (2 * live_fires.READ_CHUNK_BYTES)
        on_read = slow if "J2_VIIRS_C2_Europe" in request.full_url else None
        return FakeResponse(payload, {"Last-Modified": modified}, on_read=on_read)

    monkeypatch.setattr(live_fires, "urlopen", fake_urlopen)
    noaa20, noaa21 = FirmsProvider(clock=lambda: NOW).snapshots()
    assert noaa20.state == "current" and len(noaa20.hotspots) == 1
    assert (noaa21.state, noaa21.hotspots) == ("failed", ())
    assert "TimeoutError" in caplog.text
