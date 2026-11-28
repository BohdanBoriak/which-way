import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

from app.geodata.models import EntityId, UtcTime


class CreateIncident(BaseModel, extra="forbid"):
    scenario_id: EntityId


class Incident(BaseModel):
    incident_id: EntityId
    scenario_id: EntityId
    status: Literal["created", "active"]
    created_at: UtcTime
    forecast_id: EntityId | None


class IncidentStore:
    def __init__(self, database: Path) -> None:
        self.database = database

    def initialize(self) -> None:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    incident_id TEXT PRIMARY KEY NOT NULL,
                    scenario_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    forecast_id TEXT,
                    CHECK (
                        (status = 'created' AND forecast_id IS NULL) OR
                        (status = 'active' AND forecast_id IS NOT NULL)
                    )
                )
                """
            )

    def create(self, scenario_id: str) -> Incident:
        incident = Incident(
            incident_id=f"incident_{uuid4().hex}",
            scenario_id=scenario_id,
            status="created",
            created_at=datetime.now(UTC),
            forecast_id=None,
        )
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                """
                INSERT INTO incidents (incident_id, scenario_id, status, created_at, forecast_id)
                VALUES (:incident_id, :scenario_id, :status, :created_at, :forecast_id)
                """,
                incident.model_dump(mode="json"),
            )
        return incident

    def get(self, incident_id: str) -> Incident | None:
        with closing(sqlite3.connect(self.database)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT incident_id, scenario_id, status, created_at, forecast_id
                FROM incidents WHERE incident_id = ?
                """,
                (incident_id,),
            ).fetchone()
        return Incident.model_validate(dict(row)) if row is not None else None

    def list_active(self) -> list[Incident]:
        with closing(sqlite3.connect(self.database)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT incident_id, scenario_id, status, created_at, forecast_id
                FROM incidents WHERE status = 'active' ORDER BY created_at DESC
                """
            ).fetchall()
        return [Incident.model_validate(dict(row)) for row in rows]
