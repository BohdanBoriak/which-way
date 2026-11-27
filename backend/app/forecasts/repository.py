import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from app.forecasts.models import ForecastSnapshot, StartForecast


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

    def recovery_jobs(self) -> list[ForecastJob]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM forecasts
                WHERE status = 'running' OR (status = 'completed' AND integrity_failed_at IS NULL)
                ORDER BY rowid
                """
            ).fetchall()
            return [ForecastJob(**dict(row)) for row in rows]

    def record_integrity_failure(self, forecast_id: str) -> None:
        with self._connect() as connection:
            row = connection.execute(
                """
                UPDATE forecasts SET integrity_failed_at = ?
                WHERE forecast_id = ? AND status = 'completed' AND integrity_failed_at IS NULL
                RETURNING incident_id
                """,
                (utc_now(), forecast_id),
            ).fetchone()
            if row is None:
                return
            incident_id = row["incident_id"]
            previous = connection.execute(
                """
                SELECT forecast_id FROM forecasts
                WHERE incident_id = ? AND status = 'completed' AND integrity_failed_at IS NULL
                ORDER BY rowid DESC LIMIT 1
                """,
                (incident_id,),
            ).fetchone()
            connection.execute(
                "UPDATE incidents SET forecast_id = ?, status = ? WHERE incident_id = ? AND forecast_id = ?",
                (
                    previous["forecast_id"] if previous else None,
                    "active" if previous else "created", incident_id, forecast_id,
                ),
            )
