from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from app.config import private_storage, public_artifacts_storage
from app.engines.contracts import Engines
from app.engines.detection import detect
from app.engines.forecast import forecast
from app.engines.road_clock import plan
from app.forecasts.models import ErrorDetail, ForecastAccepted, ForecastStatus, StartForecast
from app.forecasts.orchestrator import ForecastOrchestrator, WorkerUnavailable
from app.forecasts.publisher import ForecastPublisher
from app.forecasts.repository import ForecastRepository, JobConflict
from app.geodata.models import EntityId
from app.incidents import CreateIncident, Incident, IncidentStore
from app.scenarios import ScenarioDetail, ScenarioSummary, load_scenarios


class HealthResponse(BaseModel):
    status: Literal["ok"]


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


def create_app(
    storage: Path | None = None, *, artifacts: Path | None = None, engines: Engines | None = None,
) -> FastAPI:
    if artifacts is None:
        artifacts = (
            storage.with_name(storage.name + "-artifacts") if storage is not None else public_artifacts_storage()
        )
    storage = (storage if storage is not None else private_storage()).resolve()
    if storage.is_relative_to(artifacts.resolve()) or artifacts.resolve().is_relative_to(storage):
        raise ValueError("Private storage and public artifacts must use separate directories.")
    scenes = load_scenarios(storage)
    store = IncidentStore(storage / "incidents.sqlite3")
    jobs = ForecastRepository(store.database)
    orchestrator = ForecastOrchestrator(jobs, ForecastPublisher(artifacts), engines or Engines(detect, forecast, plan))
    client_errors = {404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(store.initialize)
        await run_in_threadpool(jobs.initialize)
        await run_in_threadpool(orchestrator.start)
        try:
            yield
        finally:
            await run_in_threadpool(orchestrator.stop)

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
    def get_incident(incident_id: EntityId, response: Response) -> Incident:
        incident = store.get(incident_id)
        if incident is None:
            raise ApiError(404, "incident_not_found", "The requested incident was not found.")
        response.headers["Cache-Control"] = "no-store"
        return incident

    @app.post(
        "/api/incidents/{incident_id}/forecasts", operation_id="startForecast", tags=["Forecasts"],
        status_code=202,
        responses={
            **client_errors, 409: {"model": ErrorResponse},
            "default": {"model": ErrorResponse, "description": "Forecast start failed."},
        },
    )
    def start_forecast(incident_id: EntityId, command: StartForecast, response: Response) -> ForecastAccepted:
        incident = store.get(incident_id)
        if incident is None:
            raise ApiError(404, "incident_not_found", "The requested incident was not found.")
        scenario = scenes.get(incident.scenario_id)
        if scenario is None:
            raise ApiError(404, "scenario_not_found", "The incident's scenario is unavailable.")
        try:
            accepted = orchestrator.enqueue(incident_id, scenario, command)
        except WorkerUnavailable as error:
            raise ApiError(503, "forecast_worker_unavailable", str(error)) from error
        except JobConflict as error:
            raise ApiError(409, "forecast_in_progress", str(error)) from error
        except (ValidationError, OSError) as error:
            raise ApiError(422, "invalid_forecast_inputs", "The inputs are invalid or unavailable by the forecast cutoff.") from error
        except ValueError as error:
            raise ApiError(422, "invalid_forecast_inputs", str(error)) from error
        response.headers["Cache-Control"] = "no-store"
        return accepted

    @app.get("/api/forecasts/{forecast_id}", operation_id="getForecast", tags=["Forecasts"], responses=client_errors)
    def get_forecast(forecast_id: EntityId, response: Response) -> ForecastStatus:
        status = orchestrator.status(forecast_id)
        if status is None:
            raise ApiError(404, "forecast_not_found", "The requested forecast was not found.")
        response.headers["Cache-Control"] = "no-store"
        return status

    return app


app = create_app()
