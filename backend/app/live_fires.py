"""Adapter for keyless NASA FIRMS near-real-time active fire files.

FIRMS publishes regional 24-hour CSV files that are refreshed about every 60 minutes. The adapter downloads whole
regional files, so the provider never receives a user position. Each satellite is a separate source. A source is
current only when every regional file was retrieved and the provider reported a recent modification time.
"""

import csv
import io
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from math import isfinite
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


logger = logging.getLogger(__name__)

FIRMS_FILES = "https://firms.modaps.eosdis.nasa.gov/data/active_fire/"
FIRMS_REFERENCE = "https://www.earthdata.nasa.gov/data/tools/firms"
FIRMS_ATTRIBUTION = (
    "NASA LANCE FIRMS near-real-time VIIRS active fire data. "
    "We acknowledge the use of data from the NASA Fire Information for Resource Management System (FIRMS)."
)
REGIONS = ("Europe", "Russia_Asia")
REQUIRED_COLUMNS = frozenset({"latitude", "longitude", "acq_date", "acq_time", "confidence"})
TIMEOUT_S = 10.0
DOWNLOAD_DEADLINE_S = 20.0
LOCK_WAIT_S = DOWNLOAD_DEADLINE_S + TIMEOUT_S + 5.0  # one read may block for TIMEOUT_S after the deadline
STALE_SERVE_S = 1800.0
READ_CHUNK_BYTES = 64 * 1024
CACHE_TTL_S = 600.0
FAILURE_TTL_S = 60.0
MAX_FILE_BYTES = 16 * 1024 * 1024
STALE_AFTER = timedelta(hours=3)
FUTURE_TOLERANCE = timedelta(minutes=10)

Confidence = Literal["low", "nominal", "high"]
SourceState = Literal["current", "stale", "failed"]


@dataclass(frozen=True)
class FireFeed:
    source_id: str
    name: str
    path: str


FEEDS = (
    FireFeed("firms_viirs_noaa20_nrt", "NASA FIRMS VIIRS NOAA-20 NRT", "noaa-20-viirs-c2/csv/J1_VIIRS_C2_{region}_24h.csv"),
    FireFeed("firms_viirs_noaa21_nrt", "NASA FIRMS VIIRS NOAA-21 NRT", "noaa-21-viirs-c2/csv/J2_VIIRS_C2_{region}_24h.csv"),
)


@dataclass(frozen=True)
class Hotspot:
    source_id: str
    longitude: float
    latitude: float
    observed_at: datetime
    confidence: Confidence
    frp_mw: float | None


@dataclass(frozen=True)
class SourceSnapshot:
    source_id: str
    name: str
    state: SourceState
    updated_at: datetime | None
    retrieved_at: datetime
    hotspots: tuple[Hotspot, ...]
    rejected_rows: int = 0


class ProviderDataError(ValueError):
    pass


@dataclass(frozen=True)
class Download:
    body: bytes
    last_modified: datetime | None


Fetch = Callable[[str, float], Download]


def http_fetch(url: str, timeout_s: float, deadline_s: float = DOWNLOAD_DEADLINE_S) -> Download:
    """Download one file. timeout_s bounds each socket operation and deadline_s bounds the whole download."""
    deadline = time.monotonic() + deadline_s
    request = Request(url, headers={"User-Agent": "which-way-prototype/0.1", "Accept": "text/csv"})
    chunks: list[bytes] = []
    size = 0
    with urlopen(request, timeout=timeout_s) as response:  # noqa: S310 - fixed HTTPS provider URL
        header = response.headers.get("Last-Modified")
        while chunk := response.read(READ_CHUNK_BYTES):
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise ProviderDataError("The provider file exceeds the size limit.")
            if time.monotonic() > deadline:
                raise TimeoutError("The provider download exceeded its deadline.")
            chunks.append(chunk)
    body = b"".join(chunks)
    modified = None
    if header:
        try:
            modified = parsedate_to_datetime(header).astimezone(UTC)
        except (TypeError, ValueError):
            modified = None
    return Download(body, modified)


def _confidence(value: str) -> Confidence:
    text = value.strip().lower()
    if text in ("l", "low"):
        return "low"
    if text in ("n", "nominal"):
        return "nominal"
    if text in ("h", "high"):
        return "high"
    raise ValueError("Unknown confidence value")


def _acquired(date: str, hhmm: str) -> datetime:
    digits = hhmm.strip()
    if not digits.isdigit() or len(digits) > 4:
        raise ValueError("Invalid acquisition time")
    digits = digits.zfill(4)
    day = datetime.strptime(date.strip(), "%Y-%m-%d")
    return day.replace(hour=int(digits[:2]), minute=int(digits[2:]), tzinfo=UTC)


def parse_firms_csv(source_id: str, body: bytes, retrieved_at: datetime) -> tuple[tuple[Hotspot, ...], int]:
    """Parse a FIRMS VIIRS CSV file. Acquisition date and HHMM time are UTC in FIRMS attribute tables."""
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ProviderDataError("The provider file is not UTF-8 text.") from error
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or not REQUIRED_COLUMNS <= set(reader.fieldnames):
        raise ProviderDataError("The provider file lacks the required columns.")
    hotspots, rejected = [], 0
    for row in reader:
        try:
            lon, lat = float(row["longitude"]), float(row["latitude"])
            if not (isfinite(lon) and isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError("Invalid coordinates")
            observed = _acquired(row["acq_date"], row["acq_time"])
            if observed > retrieved_at + FUTURE_TOLERANCE:
                raise ValueError("Acquisition lies in the future")
            frp_text = (row.get("frp") or "").strip()
            frp = float(frp_text) if frp_text else None
            if frp is not None and not (isfinite(frp) and frp >= 0):
                frp = None
            hotspots.append(Hotspot(source_id, lon, lat, observed, _confidence(row["confidence"] or ""), frp))
        except (TypeError, ValueError, KeyError):
            rejected += 1
    return tuple(hotspots), rejected


def _fresh(updated_at: datetime | None, now: datetime) -> bool:
    return updated_at is not None and now - STALE_AFTER <= updated_at <= now + FUTURE_TOLERANCE


def _deduplicate(hotspots: list[Hotspot]) -> tuple[Hotspot, ...]:
    unique = {(item.longitude, item.latitude, item.observed_at): item for item in hotspots}
    return tuple(unique.values())


class FirmsProvider:
    """Retrieve current FIRMS sources with bounded timeouts and a small in-memory cache."""

    def __init__(
        self, fetch: Fetch = http_fetch, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        timeout_s: float = TIMEOUT_S, feeds: tuple[FireFeed, ...] = FEEDS,
    ) -> None:
        self.fetch = fetch
        self.clock = clock
        self.timeout_s = timeout_s
        self.feeds = feeds
        self._lock = threading.Lock()
        self._cache: tuple[float, tuple[SourceSnapshot, ...]] | None = None

    def _cached(self, max_age_s: float | None = None) -> tuple[SourceSnapshot, ...] | None:
        if self._cache is None:
            return None
        stored, value = self._cache
        if max_age_s is None:
            max_age_s = FAILURE_TTL_S if any(item.state == "failed" for item in value) else CACHE_TTL_S
        return value if time.monotonic() - stored < max_age_s else None

    def snapshots(self) -> tuple[SourceSnapshot, ...]:
        """Return sources with freshness rechecked at serving time, so a cached file cannot outlive STALE_AFTER."""
        now = self.clock()
        return tuple(
            replace(item, state="stale") if item.state == "current" and not _fresh(item.updated_at, now) else item
            for item in self._cached_or_retrieved()
        )

    def _cached_or_retrieved(self) -> tuple[SourceSnapshot, ...]:
        """Return cached sources. One caller refreshes while others reuse a recent result instead of waiting."""
        fresh = self._cached()
        if fresh is not None:
            return fresh
        if not self._lock.acquire(blocking=False):
            recent = self._cached(STALE_SERVE_S)
            if recent is not None:
                return recent
            if not self._lock.acquire(timeout=LOCK_WAIT_S):
                return self._unavailable()
        try:
            fresh = self._cached()
            if fresh is not None:
                return fresh
            value = self._retrieve()
            self._cache = (time.monotonic(), value)
            return value
        finally:
            self._lock.release()

    def _unavailable(self) -> tuple[SourceSnapshot, ...]:
        retrieved_at = self.clock()
        return tuple(SourceSnapshot(feed.source_id, feed.name, "failed", None, retrieved_at, ()) for feed in self.feeds)

    def _download(self, url: str) -> Download | Exception:
        try:
            return self.fetch(url, self.timeout_s)
        except (HTTPError, URLError, HTTPException, TimeoutError, OSError, ProviderDataError) as error:
            return error

    def _retrieve(self) -> tuple[SourceSnapshot, ...]:
        retrieved_at = self.clock()
        urls = {(feed.source_id, region): FIRMS_FILES + feed.path.format(region=region)
                for feed in self.feeds for region in REGIONS}
        with ThreadPoolExecutor(max_workers=len(urls)) as pool:
            results = dict(zip(urls, pool.map(self._download, urls.values())))
        return tuple(self._snapshot(feed, results, retrieved_at) for feed in self.feeds)

    def _snapshot(self, feed: FireFeed, results: dict, retrieved_at: datetime) -> SourceSnapshot:
        hotspots: list[Hotspot] = []
        rejected = 0
        modified: list[datetime | None] = []
        for region in REGIONS:
            result = results[(feed.source_id, region)]
            try:
                if isinstance(result, Exception):
                    raise result
                parsed, bad = parse_firms_csv(feed.source_id, result.body, retrieved_at)
            except (HTTPError, URLError, HTTPException, TimeoutError, OSError, ProviderDataError) as error:
                logger.warning("Live fire source %s region %s failed: %s", feed.source_id, region, type(error).__name__)
                return SourceSnapshot(feed.source_id, feed.name, "failed", None, retrieved_at, ())
            hotspots.extend(parsed)
            rejected += bad
            modified.append(result.last_modified)
        known = [value for value in modified if value is not None]
        updated_at = min(known) if len(known) == len(modified) else None
        current = updated_at is not None and all(_fresh(value, retrieved_at) for value in known)
        return SourceSnapshot(
            feed.source_id, feed.name, "current" if current else "stale", updated_at, retrieved_at,
            _deduplicate(hotspots), rejected,
        )
