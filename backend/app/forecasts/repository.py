import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter

from app.engines.contracts import RoadClockEdge, RoadClockMetadata
from app.forecasts.models import ForecastSnapshot, StartForecast
from app.geodata.models import RoadNetwork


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


@dataclass(frozen=True)
class StoredRoadClock:
    forecast_id: str
    graph: RoadNetwork
    edges: tuple[RoadClockEdge, ...]
    metadata: RoadClockMetadata
    reference_time: datetime
    horizon_s: int


_CLOCK_EDGES = TypeAdapter(tuple[RoadClockEdge, ...])
_CLOCK_METADATA = TypeAdapter(RoadClockMetadata)


class ForecastRepository:
    def __init__(self, database: Path) -> None:
        self.database = database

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

    def record_road_clock(self, forecast_id: str, result_json: str) -> None:
        with self._connect() as connection:
            result = connection.execute(
                """
                INSERT INTO forecast_road_clock (forecast_id, result_json)
                SELECT forecast_id, ? FROM forecasts
                WHERE forecast_id = ? AND status = 'running' AND stage = 'planner'
                """,
                (result_json, forecast_id),
            )
            if result.rowcount != 1:
                raise InvalidTransition("Can only record Road Clock at the planner stage.")

    def load_road_clock(self, forecast_id: str) -> StoredRoadClock | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT clock.result_json, job.snapshot_json, job.request_json
                FROM forecast_road_clock AS clock JOIN forecasts AS job USING (forecast_id)
                WHERE job.forecast_id = ? AND job.status = 'completed' AND job.integrity_failed_at IS NULL
                """,
                (forecast_id,),
            ).fetchone()
        if row is None:
            return None
        graph = ForecastSnapshot.model_validate_json(row["snapshot_json"]).inputs.road_network
        request = StartForecast.model_validate_json(row["request_json"])
        data = json.loads(row["result_json"])
        edges = _CLOCK_EDGES.validate_python(data["edges"])
        if tuple(edge.edge_id for edge in edges) != tuple(edge.edge_id for edge in graph.edges):
            raise InvalidTransition("Stored Road Clock does not match the directed snapshot graph.")
        return StoredRoadClock(
            forecast_id, graph, edges, _CLOCK_METADATA.validate_python(data["metadata"]),
            request.forecast_reference_time, request.forecast_horizon_s,
        )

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
