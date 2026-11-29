import json
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal

from app.engines.contracts import RoadClockEdge, RoadClockMetadata
from app.forecasts.models import ForecastSnapshot, StartForecast
from app.forecasts.road_clock_record import CLOCK_RECORD, RoadClockRecord, decode_record, validate_record
from app.geodata.models import RoadNetwork


# Validated Road Clocks kept in memory per repository (a large live or EMSR435 clock is tens of MB).
VERIFIED_ROAD_CLOCKS = 4

JobStatus = Literal["pending", "running", "completed", "failed"]
Stage = Literal["detection", "forecast", "planner", "validation", "publication"]
NEXT_STAGE = {"forecast": "detection", "planner": "forecast", "validation": "planner"}


class JobConflict(Exception):
    pass


class InvalidTransition(Exception):
    pass


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class ForecastJob:
    forecast_id: str
    incident_id: str
    scenario_id: str
    created_at: str
    status: JobStatus
    request_json: str
    snapshot_json: str
    stage: Stage | None
    started_at: str | None
    finished_at: str | None
    error_code: str | None
    error_message: str | None
    manifest_url: str | None
    receipt_json: str | None
    integrity_failed_at: str | None
    road_clock_sha256: str | None


@dataclass(frozen=True)
class StoredRoadClock:
    forecast_id: str
    snapshot: ForecastSnapshot
    edges: tuple[RoadClockEdge, ...]
    metadata: RoadClockMetadata
    reference_time: datetime
    horizon_s: int

    @property
    def graph(self) -> RoadNetwork:
        return self.snapshot.inputs.road_network


def _road_clock_digest(forecast_id: str, snapshot_json: str, request_json: str, result_json: str) -> str:
    digest = sha256()
    for value in (forecast_id, snapshot_json, request_json, result_json):
        digest.update(value.encode("utf-8"))
        digest.update(b"\0")  # JSON encodes any literal NUL, so the separator is unambiguous.
    return digest.hexdigest()


class ForecastRepository:
    def __init__(self, database: Path) -> None:
        self.database = database
        # Validated Road Clocks by (forecast_id, seal). The seal is the SHA-256 over the exact private bytes, so a
        # hit returns what validation of those bytes would return; changed bytes carry another seal.
        self._verified: OrderedDict[tuple[str, str], StoredRoadClock] = OrderedDict()
        self._verified_lock = threading.Lock()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS forecasts (
                    forecast_id TEXT PRIMARY KEY NOT NULL,
                    incident_id TEXT NOT NULL REFERENCES incidents(incident_id),
                    scenario_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed')),
                    request_json TEXT NOT NULL,
                    snapshot_json TEXT NOT NULL,
                    stage TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    manifest_url TEXT,
                    receipt_json TEXT,
                    integrity_failed_at TEXT,
                    road_clock_sha256 TEXT,
                    CHECK (status <> 'completed' OR (manifest_url IS NOT NULL AND receipt_json IS NOT NULL)),
                    CHECK (status <> 'failed' OR (error_code IS NOT NULL AND error_message IS NOT NULL))
                );
                CREATE UNIQUE INDEX IF NOT EXISTS forecasts_one_open_incident
                ON forecasts(incident_id) WHERE status IN ('pending', 'running');
                CREATE TABLE IF NOT EXISTS forecast_science (
                    forecast_id TEXT PRIMARY KEY NOT NULL REFERENCES forecasts(forecast_id),
                    metadata_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS forecast_road_clock (
                    forecast_id TEXT PRIMARY KEY NOT NULL REFERENCES forecasts(forecast_id),
                    result_json TEXT NOT NULL
                );
                """
            )
            columns = connection.execute("PRAGMA table_info(forecasts)").fetchall()
            if "road_clock_sha256" not in {column["name"] for column in columns}:
                connection.execute("ALTER TABLE forecasts ADD COLUMN road_clock_sha256 TEXT")

    def enqueue(
        self, forecast_id: str, incident_id: str, request: StartForecast, snapshot: ForecastSnapshot,
    ) -> None:
        with self._connect() as connection:
            result = connection.execute(
                """
                INSERT INTO forecasts
                    (forecast_id, incident_id, scenario_id, created_at, status, request_json, snapshot_json)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                ON CONFLICT(incident_id) WHERE status IN ('pending', 'running') DO NOTHING
                """,
                (
                    forecast_id, incident_id, snapshot.inputs.scenario_id, utc_now(),
                    request.model_dump_json(exclude_none=True), snapshot.model_dump_json(),
                ),
            )
            if result.rowcount != 1:
                raise JobConflict("The incident already has a pending or running forecast.")

    def get(self, forecast_id: str) -> ForecastJob | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM forecasts WHERE forecast_id = ?", (forecast_id,)).fetchone()
            return ForecastJob(**dict(row)) if row is not None else None

    def claim(self) -> ForecastJob | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                UPDATE forecasts SET status = 'running', stage = 'detection', started_at = ?
                WHERE rowid = (SELECT rowid FROM forecasts WHERE status = 'pending' ORDER BY rowid LIMIT 1)
                RETURNING *
                """,
                (utc_now(),),
            ).fetchone()
            return ForecastJob(**dict(row)) if row is not None else None

    def advance(self, forecast_id: str, stage: Literal["forecast", "planner", "validation"]) -> None:
        with self._connect() as connection:
            result = connection.execute(
                "UPDATE forecasts SET stage = ? WHERE forecast_id = ? AND status = 'running' AND stage = ?",
                (stage, forecast_id, NEXT_STAGE[stage]),
            )
            if result.rowcount != 1:
                raise InvalidTransition(f"Cannot advance forecast to {stage}.")

    def record_science(self, forecast_id: str, metadata_json: str) -> None:
        with self._connect() as connection:
            result = connection.execute(
                """
                INSERT INTO forecast_science (forecast_id, metadata_json)
                SELECT forecast_id, ? FROM forecasts
                WHERE forecast_id = ? AND status = 'running' AND stage = 'forecast'
                """,
                (metadata_json, forecast_id),
            )
            if result.rowcount != 1:
                raise InvalidTransition("Can only record scientific metadata during forecast computation.")

    def record_publication(self, forecast_id: str, receipt: dict[str, str]) -> None:
        if not receipt:
            raise ValueError("A publication receipt is required.")
        with self._connect() as connection:
            result = connection.execute(
                """
                UPDATE forecasts SET stage = 'publication', receipt_json = ?
                WHERE forecast_id = ? AND status = 'running' AND stage = 'validation'
                """,
                (json.dumps(receipt, sort_keys=True), forecast_id),
            )
            if result.rowcount != 1:
                raise InvalidTransition("Cannot record publication before validation.")

    def record_road_clock(self, forecast_id: str, record: RoadClockRecord) -> None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT snapshot_json, request_json FROM forecasts
                WHERE forecast_id = ? AND status = 'running' AND stage = 'planner'
                    AND road_clock_sha256 IS NULL
                """,
                (forecast_id,),
            ).fetchone()
            if row is None:
                raise InvalidTransition("Can only record Road Clock once during the planner stage.")
            snapshot_json, request_json = row
            snapshot = ForecastSnapshot.model_validate_json(snapshot_json)
            request = StartForecast.model_validate_json(request_json)
            validate_record(record, snapshot, request)
            result_json = CLOCK_RECORD.dump_json(record, warnings="error").decode("utf-8")
            CLOCK_RECORD.validate_json(result_json, strict=True)
            digest = _road_clock_digest(forecast_id, snapshot_json, request_json, result_json)
            result = connection.execute(
                """
                UPDATE forecasts SET road_clock_sha256 = ?
                WHERE forecast_id = ? AND status = 'running' AND stage = 'planner'
                    AND road_clock_sha256 IS NULL AND snapshot_json = ? AND request_json = ?
                """,
                (digest, forecast_id, snapshot_json, request_json),
            )
            if result.rowcount != 1:
                raise InvalidTransition("Can only record Road Clock at the planner stage.")
            connection.execute(
                "INSERT INTO forecast_road_clock (forecast_id, result_json) VALUES (?, ?)",
                (forecast_id, result_json),
            )

    def _road_clock_row(self, forecast_id: str) -> sqlite3.Row | None:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT job.forecast_id, job.status, job.integrity_failed_at, job.road_clock_sha256,
                       job.snapshot_json, job.request_json, clock.result_json
                FROM forecasts AS job LEFT JOIN forecast_road_clock AS clock USING (forecast_id)
                WHERE job.forecast_id = ?
                """,
                (forecast_id,),
            ).fetchone()

    @staticmethod
    def _road_clock_matches_digest(row: sqlite3.Row) -> bool:
        snapshot, request, result = (row[key] for key in ("snapshot_json", "request_json", "result_json"))
        return all(isinstance(value, str) for value in (snapshot, request, result)) and (
            row["road_clock_sha256"] == _road_clock_digest(row["forecast_id"], snapshot, request, result)
        )

    def road_clock_intact(self, forecast_id: str) -> bool:
        row = self._road_clock_row(forecast_id)
        # Jobs issued before the private seal remain valid public forecasts.
        return row is not None and (row["road_clock_sha256"] is None or self._road_clock_matches_digest(row))

    def load_road_clock(self, forecast_id: str) -> StoredRoadClock | None:
        row = self._road_clock_row(forecast_id)
        if (
            row is None or row["status"] != "completed" or row["integrity_failed_at"] is not None
            or row["road_clock_sha256"] is None or not self._road_clock_matches_digest(row)
        ):
            return None
        key = (forecast_id, row["road_clock_sha256"])
        with self._verified_lock:
            cached = self._verified.get(key)
            if cached is not None:
                self._verified.move_to_end(key)
                return cached
        try:
            snapshot = ForecastSnapshot.model_validate_json(row["snapshot_json"])
            request = StartForecast.model_validate_json(row["request_json"])
            record = decode_record(row["result_json"])
            validate_record(record, snapshot, request)
        except ValueError:
            return None
        clock = StoredRoadClock(
            forecast_id, snapshot, record.edges, record.metadata, record.reference_time, record.horizon_s,
        )
        with self._verified_lock:
            self._verified[key] = clock
            self._verified.move_to_end(key)
            while len(self._verified) > VERIFIED_ROAD_CLOCKS:
                self._verified.popitem(last=False)
        return clock

    def complete(self, forecast_id: str, manifest_url: str) -> None:
        with self._connect() as connection:
            row = connection.execute(
                """
                UPDATE forecasts SET status = 'completed', finished_at = ?, manifest_url = ?
                WHERE forecast_id = ? AND status = 'running' AND stage = 'publication'
                    AND receipt_json IS NOT NULL
                RETURNING incident_id
                """,
                (utc_now(), manifest_url, forecast_id),
            ).fetchone()
            if row is None:
                raise InvalidTransition("Only a running forecast with a publication receipt can complete.")
            connection.execute(
                "UPDATE incidents SET status = 'active', forecast_id = ? WHERE incident_id = ?",
                (forecast_id, row["incident_id"]),
            )

    def fail(self, forecast_id: str, code: str, message: str) -> None:
        with self._connect() as connection:
            result = connection.execute(
                """
                UPDATE forecasts SET status = 'failed', finished_at = ?, error_code = ?, error_message = ?
                WHERE forecast_id = ? AND status IN ('pending', 'running')
                """,
                (utc_now(), code, message, forecast_id),
            )
            if result.rowcount != 1:
                raise InvalidTransition("Only a pending or running forecast can fail.")

    def recovery_jobs(self, *, include_completed: bool) -> list[ForecastJob]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM forecasts
                WHERE status = 'running' OR (? AND status = 'completed' AND integrity_failed_at IS NULL)
                ORDER BY rowid
                """,
                (include_completed,),
            ).fetchall()
            return [ForecastJob(**dict(row)) for row in rows]

    def fallback_candidates(self, forecast_id: str) -> list[tuple[str, str]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT prior.forecast_id, prior.receipt_json
                FROM forecasts AS damaged
                JOIN incidents AS incident ON incident.forecast_id = damaged.forecast_id
                JOIN forecasts AS prior ON prior.incident_id = incident.incident_id AND prior.rowid < damaged.rowid
                WHERE damaged.forecast_id = ? AND prior.status = 'completed' AND prior.integrity_failed_at IS NULL
                ORDER BY prior.rowid DESC
                """,
                (forecast_id,),
            ).fetchall()
            return [(row["forecast_id"], row["receipt_json"]) for row in rows]

    def record_integrity_failure(
        self, forecast_id: str, damaged_predecessors: list[str], verified_fallback: str | None,
    ) -> list[str]:
        with self._connect() as connection:
            marked = []
            detected_at = utc_now()
            for damaged_id in (forecast_id, *damaged_predecessors):
                result = connection.execute(
                    """
                    UPDATE forecasts SET integrity_failed_at = ?
                    WHERE forecast_id = ? AND status = 'completed' AND integrity_failed_at IS NULL
                    """,
                    (detected_at, damaged_id),
                )
                if result.rowcount:
                    marked.append(damaged_id)
            # A publication may have activated a newer forecast while the candidates were being hashed.
            connection.execute(
                """
                UPDATE incidents SET forecast_id = ?, status = ? WHERE forecast_id = ?
                """,
                (verified_fallback, "active" if verified_fallback else "created", forecast_id),
            )
            return marked
