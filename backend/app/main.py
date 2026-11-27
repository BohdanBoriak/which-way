from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, StringConstraints

from app.config import private_storage
from app.geodata.models import EntityId, Text
from app.incidents import CreateIncident, Incident, IncidentStore
from app.scenarios import ScenarioDetail, ScenarioSummary, load_scenarios


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ErrorDetail(BaseModel):
    code: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
    message: Text


class ErrorResponse(BaseModel):
    error: ErrorDetail


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = ErrorDetail(code=code, message=message)


def _error_response(error: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code, content=ErrorResponse(error=error.detail).model_dump()
    )


def create_app(storage: Path | None = None) -> FastAPI:
    storage = storage if storage is not None else private_storage()
    scenes = load_scenarios(storage)
    store = IncidentStore(storage / "incidents.sqlite3")
    client_errors = {404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        yield

    app = FastAPI(title="WHICH WAY", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(ApiError)
    async def handle_api_error(_: Request, error: ApiError) -> JSONResponse:
        return _error_response(error)

    @app.exception_handler(RequestValidationError)
    async def handle_invalid_request(_: Request, __: RequestValidationError) -> JSONResponse:
        return _error_response(ApiError(422, "invalid_request", "Check the request fields and types."))

    @app.get("/api/health", operation_id="getHealth", tags=["System"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/api/scenarios", operation_id="listScenarios", tags=["Scenarios"])
    def list_scenarios() -> list[ScenarioSummary]:
        return [definition.detail() for definition in scenes.values()]

    @app.get("/api/scenarios/{scenario_id}", operation_id="getScenario", tags=["Scenarios"], responses=client_errors)
    def get_scenario(scenario_id: EntityId) -> ScenarioDetail:
        definition = scenes.get(scenario_id)
        if definition is None:
            raise ApiError(404, "scenario_not_found", "The requested scenario was not found.")
        return definition.detail()

    @app.post(
        "/api/incidents",
        operation_id="createIncident",
        tags=["Incidents"],
        status_code=201,
        responses=client_errors,
    )
    def create_incident(command: CreateIncident) -> Incident:
        if command.scenario_id not in scenes:
            raise ApiError(404, "scenario_not_found", "The requested scenario was not found.")
        return store.create(command.scenario_id)

    @app.get("/api/incidents/{incident_id}", operation_id="getIncident", tags=["Incidents"], responses=client_errors)
    def get_incident(incident_id: EntityId) -> Incident:
        incident = store.get(incident_id)
        if incident is None:
            raise ApiError(404, "incident_not_found", "The requested incident was not found.")
        return incident

    return app


app = create_app()
