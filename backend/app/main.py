import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from app.alerts.camf import DEMO_WARNING, CamfError, decode_alert, encode_alert
from app.alerts.models import (
    AlertFromPayload, AlertValidation, DecodeAlertRequest, DecodeAlertResult, EncodeAlertRequest, EncodeAlertResult,
)
from app.config import (
    evacuation_preview_enabled, live_fires_enabled, location_search_radius_m, private_storage, public_artifacts_storage,
    route_attach_m, routing_margin_s, walk_max_m, walk_min_fire_m,
)
from app.engines.contracts import Engines
from app.engines.detection import detect
from app.engines.forecast import forecast
from app.demo import DemoConfiguration, configured_demo_incident, resolve_demo
from app.engines.road_clock import plan
from app.forecasts.models import ErrorDetail, ForecastAccepted, ForecastStatus, StartForecast
from app.forecasts.orchestrator import ForecastOrchestrator, WorkerUnavailable
from app.forecasts.publisher import ForecastPublisher
from app.forecasts.repository import ForecastRepository, JobConflict
from app.geodata.models import EntityId
from app.incidents import CreateIncident, Incident, IncidentStore
from app.live_fires import FirmsProvider
from app.live_layer import LiveFires, disabled_layer, failed_layer, live_layer, parse_bbox
from app.live_guidance import LiveGuidance, LiveGuidanceRequest, LiveGuidanceService, builds_per_hour
from app.live_scenarios import CreateLiveScenario, LiveScenarioBuilder, LiveScenarioError, LiveScenarioRegistry
from app.location import (
    HazardMatch, LocationAssessment, LocationAssessmentRequest, assess, check_request_time, failed_assessment,
    hazard_onset, position_problem, uncertainty_m,
)
from app.route_preview import explain_route
from app.routes import (
    RouteOptions, RouteOptionsRequest, RouteRequest, RouteResult, RouteUnavailable, evaluate_route, risk_reason,
    route_risk, route_warnings,
)
from app.safe_points import WalkingRules, fire_extent
from app.scenarios import LIVE_PREFIX, ScenarioDetail, ScenarioSummary, load_scenarios


logger = logging.getLogger(__name__)
NO_STORE_ERRORS = frozenset({"/api/routes", "/api/routes/options", "/api/location/assessment", "/api/live-fires", "/api/live-scenarios", "/api/live-guidance"})
LIVE_FIRES_CACHE = "public, max-age=120"
# Downloads of an operator live build end within this, behind the proxy's 60 s read timeout.
LIVE_DOWNLOAD_BUDGET_S = 45.0


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ErrorResponse(BaseModel):
    error: ErrorDetail


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = ErrorDetail(code=code, message=message)


def _error_response(request: Request, error: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code, content=ErrorResponse(error=error.detail).model_dump(),
        headers={"Cache-Control": "no-store"} if request.url.path in NO_STORE_ERRORS else None,
    )


def create_app(
    storage: Path | None = None, *, artifacts: Path | None = None, engines: Engines | None = None,
    fire_provider: FirmsProvider | None = None, live_builder: LiveScenarioBuilder | None = None,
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
    margin_s = routing_margin_s()
    preview = evacuation_preview_enabled()
    preview_option = {"evacuation_preview_margin_s": margin_s} if preview else {}
    orchestrator = ForecastOrchestrator(
        jobs, ForecastPublisher(artifacts), engines or Engines(detect, forecast, plan), **preview_option,
    )
    client_errors = {404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}}
    search_radius_m = location_search_radius_m()
    attach_m = route_attach_m()
    walking_rules = WalkingRules(max_m=walk_max_m(), min_fire_m=walk_min_fire_m())
    if fire_provider is None and live_fires_enabled():
        fire_provider = FirmsProvider()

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
    async def handle_api_error(request: Request, error: ApiError) -> JSONResponse:
        return _error_response(request, error)

    @app.exception_handler(RequestValidationError)
    async def handle_invalid_request(request: Request, _: RequestValidationError) -> JSONResponse:
        return _error_response(request, ApiError(422, "invalid_request", "Check the request fields and types."))

    @app.get("/api/health", operation_id="getHealth", tags=["System"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/api/scenarios", operation_id="listScenarios", tags=["Scenarios"])
    def list_scenarios() -> list[ScenarioSummary]:
        return [definition.detail() for definition in list(scenes.values())]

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

    route_responses = {
        **client_errors,
        200: {"headers": {"Cache-Control": {"required": True, "schema": {"type": "string", "const": "no-store"}}}},
        409: {"model": ErrorResponse, "description": "The forecast has not completed or belongs to a different incident."},
        "default": {"model": ErrorResponse, "description": "Route evaluation failed."},
    }

    def pinned_clock(command: RouteOptionsRequest):
        """Check the incident, forecast and destination; return the verified Road Clock or None."""
        incident = store.get(command.incident_id)
        if incident is None:
            raise ApiError(404, "incident_not_found", "The requested incident was not found.")
        job = jobs.get(command.forecast_id)
        if job is None:
            raise ApiError(404, "forecast_not_found", "The requested forecast was not found.")
        if job.incident_id != incident.incident_id or job.scenario_id != incident.scenario_id:
            raise ApiError(409, "forecast_incident_mismatch", "The forecast does not belong to the requested incident.")
        if job.status != "completed":
            raise ApiError(409, "forecast_not_completed", "Route evaluation requires a completed forecast.")

        status = orchestrator.status(job.forecast_id)
        clock = jobs.load_road_clock(job.forecast_id) if status is not None and status.status == "completed" else None
        if clock is None or clock.snapshot.inputs.scenario_id != job.scenario_id:
            return None
        if command.destination_id is not None and all(
            item.destination_id != command.destination_id for item in clock.snapshot.destinations
        ):
            raise ApiError(404, "destination_not_found", "The requested destination was not found in the pinned forecast.")
        return clock

    def route_result(command: RouteRequest, clock) -> tuple[RouteResult, float]:
        if clock is None:
            reason = "The completed forecast has no verified private Road Clock data."
            return RouteUnavailable(
                forecast_id=command.forecast_id, travel_mode=command.travel_mode, status="insufficient_data",
                warnings=route_warnings(margin_s, travel_mode=command.travel_mode),
                reason=reason, risk=route_risk((risk_reason("insufficient_data", "caution", reason),)),
            ), margin_s
        pinned_margin = clock.snapshot.evacuation_preview_margin_s
        selected_margin = margin_s if pinned_margin is None else pinned_margin
        fire = fire_extent(artifacts, clock) if command.travel_mode == "walking" else None
        return evaluate_route(
            command, clock, selected_margin, attach_m, walking=walking_rules, fire=fire,
        ), selected_margin

    @app.post(
        "/api/routes", operation_id="calculateRoute", tags=["Routing"],
        response_model=RouteResult, response_model_exclude_none=True, responses=route_responses,
    )
    def calculate_route(command: RouteRequest, request: Request, response: Response) -> RouteResult | JSONResponse:
        clock = pinned_clock(command)
        response.headers["Cache-Control"] = "no-store"
        result, selected_margin = route_result(command, clock)
        if preview and request.query_params.getlist("include_explanation") == ["true"]:
            explanation = explain_route(command, clock, result, selected_margin, attach_m)
            return JSONResponse({
                **result.model_dump(mode="json", exclude_none=True),
                "explanation": explanation.model_dump(mode="json", exclude_none=True),
            }, headers={"Cache-Control": "no-store"})
        return result

    @app.post(
        "/api/routes/options", operation_id="calculateRouteOptions", tags=["Routing"],
        response_model=RouteOptions, response_model_exclude_none=True, responses=route_responses,
    )
    def calculate_route_options(command: RouteOptionsRequest, response: Response) -> RouteOptions:
        """Evaluate driving and walking for one origin and departure, exactly as two route requests would."""
        clock = pinned_clock(command)
        response.headers["Cache-Control"] = "no-store"
        return RouteOptions(
            driving=route_result(command.for_mode("driving"), clock)[0],
            walking=route_result(command.for_mode("walking"), clock)[0],
        )

    demo_incident = configured_demo_incident()

    @app.get("/api/demo", operation_id="getDemo", tags=["Demonstration"], responses={
        200: {"headers": {"Cache-Control": {"required": True, "schema": {"type": "string", "const": "no-store"}}}},
    })
    def get_demo(response: Response) -> DemoConfiguration:
        response.headers["Cache-Control"] = "no-store"
        return resolve_demo(
            demo_incident, scenes=scenes, active=store.list_active, get=store.get, status=orchestrator.status,
            route_data=lambda forecast_id: jobs.load_road_clock(forecast_id) is not None,
        )

    def incident_hazard(incident: Incident, command: LocationAssessmentRequest, now: datetime) -> HazardMatch | None:
        if incident.forecast_id is None:
            return None
        status = orchestrator.status(incident.forecast_id)
        if status is None or status.status != "completed":
            raise ValueError("The active forecast is not completed and verified.")
        folder = artifacts / "forecasts" / incident.forecast_id
        manifest = json.loads((folder / "manifest.json").read_bytes())
        start = datetime.fromisoformat(manifest["forecast_reference_time"].replace("Z", "+00:00"))
        if not start <= now <= start + timedelta(seconds=manifest["forecast_horizon_s"]):
            return None
        layer = next((item for item in manifest["layers"] if item["role"] == "hazard_forecast"), None)
        if layer is None:
            return None
        lon, lat = command.position.coordinates
        onset = hazard_onset(json.loads((folder / Path(layer["url"]).name).read_bytes()), lon, lat, uncertainty_m(command))
        return HazardMatch(incident.incident_id, incident.forecast_id, onset) if onset is not None else None

    def current_hazard(command: LocationAssessmentRequest, now: datetime) -> tuple[HazardMatch | None, bool]:
        """Match published forecasts of active current incidents. Report whether any incident could not be checked."""
        failed = False
        for incident in store.list_active():
            scenario = scenes.get(incident.scenario_id)
            if scenario is None or scenario.inputs.scenario_type != "current":
                continue
            try:
                match = incident_hazard(incident, command, now)
            except Exception as error:  # noqa: BLE001 - one damaged forecast must not hide live observations
                logger.warning("Hazard check skipped a damaged current forecast: %s", type(error).__name__)
                failed = True
                continue
            if match is not None:
                return match, failed
        return None, failed

    @app.post(
        "/api/location/assessment", operation_id="assessLocation", tags=["Location"],
        responses={
            200: {"headers": {"Cache-Control": {"required": True, "schema": {"type": "string", "const": "no-store"}}}},
            422: {"model": ErrorResponse},
        },
    )
    def assess_location(command: LocationAssessmentRequest, response: Response) -> LocationAssessment:
        response.headers["Cache-Control"] = "no-store"
        now = datetime.now(UTC)
        try:
            check_request_time(command, now)
        except ValueError as error:
            raise ApiError(422, "invalid_request", str(error)) from error
        try:
            hazard, hazard_failed = current_hazard(command, now)
            snapshots = None
            if fire_provider is not None and position_problem(command, now) != "outside_coverage":
                snapshots = fire_provider.snapshots()
            return assess(
                command, now, search_radius_m, hazard=hazard, snapshots=snapshots, hazard_check_failed=hazard_failed,
            )
        except Exception as error:  # noqa: BLE001 - every technical failure becomes an explicit unavailable result
            logger.warning("Location assessment failed: %s", type(error).__name__)
            return failed_assessment(command, now, search_radius_m)

    @app.get(
        "/api/live-fires", operation_id="listLiveFires", tags=["Location"],
        responses={
            200: {"headers": {"Cache-Control": {"required": True, "schema": {"type": "string", "const": LIVE_FIRES_CACHE}}}},
            422: {"model": ErrorResponse},
        },
    )
    def list_live_fires(bbox: Annotated[str, Query(max_length=200)], response: Response) -> LiveFires:
        try:
            box = parse_bbox(bbox)
        except ValueError as error:
            raise ApiError(422, "invalid_request", str(error)) from error
        response.headers["Cache-Control"] = LIVE_FIRES_CACHE
        if fire_provider is None:
            return disabled_layer()
        try:
            return live_layer(fire_provider.snapshots(), box, datetime.now(UTC))
        except Exception as error:  # noqa: BLE001 - a provider failure is an explicit unavailable layer
            logger.warning("Live fire layer failed: %s", type(error).__name__)
            return failed_layer()

    def forecast_window(forecast_id: str) -> tuple[datetime, datetime] | None:
        try:
            manifest = json.loads((artifacts / "forecasts" / forecast_id / "manifest.json").read_bytes())
            start = datetime.fromisoformat(manifest["forecast_reference_time"].replace("Z", "+00:00"))
            return start, start + timedelta(seconds=manifest["forecast_horizon_s"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def live_scenarios_in_use() -> set[str]:
        """Live scenarios that must not be pruned: a forecast still running, or an active incident still valid now."""
        now = datetime.now(UTC)
        used = {scenario_id for scenario_id, _, _ in list(guidance.inflight)}
        for incident in store.list_active():
            if incident.scenario_id.startswith(LIVE_PREFIX) and incident.forecast_id is not None:
                window = forecast_window(incident.forecast_id)
                if window is not None and now < window[1]:
                    used.add(incident.scenario_id)
        return used

    live_registry = LiveScenarioRegistry(storage, scenes, protected=live_scenarios_in_use)
    live_builder = live_builder or LiveScenarioBuilder()

    @app.post(
        "/api/live-scenarios", operation_id="createLiveScenario", tags=["Scenarios"], status_code=201,
        responses={
            409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}, 502: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    def create_live_scenario(command: CreateLiveScenario, response: Response) -> ScenarioDetail:
        """Build a current scenario from the live FIRMS detection nearest to the position."""
        response.headers["Cache-Control"] = "no-store"
        if fire_provider is None:
            raise ApiError(503, "live_fires_unavailable", "Live satellite fire observations are disabled.")
        try:
            live_registry.ensure_capacity()  # before any download
            snapshots = fire_provider.snapshots()
            scenario = live_builder.build(
                snapshots, command.position.coordinates, deadline=time.monotonic() + LIVE_DOWNLOAD_BUDGET_S,
            )
            live_registry.register(scenario)
        except LiveScenarioError as error:
            raise ApiError(error.status_code, error.code, error.message) from error
        except Exception as error:  # noqa: BLE001 - validation or an unexpected build failure; log only the type
            logger.warning("Live scenario build failed: %s", type(error).__name__)
            raise ApiError(422, "invalid_live_inputs", "The live inputs for this area did not pass validation.") from error
        return scenario.detail()

    guidance = LiveGuidanceService(
        provider=fire_provider, builder=live_builder, registry=live_registry, scenes=scenes, store=store,
        orchestrator=orchestrator, window=forecast_window, radius_m=search_radius_m,
        max_builds_per_hour=builds_per_hour(),
    )

    @app.post(
        "/api/live-guidance", operation_id="requestLiveGuidance", tags=["Location"],
        responses={
            200: {"headers": {"Cache-Control": {"required": True, "schema": {"type": "string", "const": "no-store"}}}},
            422: {"model": ErrorResponse},
        },
    )
    async def request_live_guidance(command: LiveGuidanceRequest, response: Response) -> LiveGuidance:
        """Forecast for the live detection nearest to a point, reused or built on demand, for public routing."""
        response.headers["Cache-Control"] = "no-store"
        try:
            return await guidance.guide(command.position.coordinates)
        except LiveScenarioError as error:
            raise ApiError(error.status_code, error.code, error.message) from error

    alert_errors = {422: {"model": ErrorResponse}, "default": {"model": ErrorResponse}}

    @app.post("/api/alerts/encode", operation_id="encodeAlert", tags=["Galileo EWSS"], responses=alert_errors)
    def encode_demo_alert(command: EncodeAlertRequest) -> EncodeAlertResult:
        alert = command.alert
        try:
            result = encode_alert(alert.area.to_ellipse(), alert.onset_time, alert.duration_s, command.reference_time)
        except CamfError as error:
            raise ApiError(422, "invalid_camf", str(error)) from error
        return EncodeAlertResult(
            specification_version=command.specification_version, demonstration_only=True,
            encoded_message=result.encoded_message, validation=AlertValidation(status="valid", warnings=result.warnings),
        )

    @app.post("/api/alerts/decode", operation_id="decodeAlert", tags=["Galileo EWSS"], responses=alert_errors)
    def decode_demo_alert(command: DecodeAlertRequest) -> DecodeAlertResult:
        try:
            result = decode_alert(command.encoded_message, command.reference_time)
        except CamfError as error:
            raise ApiError(422, "invalid_camf", "The demonstration message is not a supported CAMF payload.") from error
        return DecodeAlertResult(
            specification_version=command.specification_version, demonstration_only=True,
            alert=AlertFromPayload.from_decoded(result),
            validation=AlertValidation(status="valid", warnings=(
                DEMO_WARNING, "Decoded geometry has CAMF quantization. The onset is relative to the supplied reference week.",
            )),
        )

    return app


app = create_app()
