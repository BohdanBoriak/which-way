import json
import logging
import sqlite3
from dataclasses import asdict, replace
from datetime import datetime
from threading import Event, Lock, Thread
from uuid import uuid4

from app.engines.contracts import DetectionError, Engines, ForecastConfig, ForecastError
from app.engines.deadlines import latest_departures
from app.engines.destinations import bind_destinations, eligible_destination, unique_nodes
from app.forecasts.artifacts import Publication, build_artifacts, utc
from app.forecasts.models import (
    ErrorDetail, ForecastAccepted, ForecastCompleted, ForecastFailed, ForecastInProgress, ForecastSnapshot,
    ForecastStatus, StartForecast, make_snapshot,
)
from app.forecasts.publisher import ForecastPublisher
from app.forecasts.repository import ForecastJob, ForecastRepository, InvalidTransition
from app.forecasts.road_clock_record import RoadClockRecord
from app.scenarios import ScenarioDefinition


logger = logging.getLogger(__name__)
INTEGRITY_ERROR = ErrorDetail(code="artifact_integrity_error", message="The published forecast failed its integrity check.")
DB_RETRY_DELAYS = (0.1, 0.25, 0.5)
DB_RECHECK_INTERVAL = 5.0
RETRYABLE_SQLITE_CODES = {
    sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_FULL,
}
STAGE_ERRORS = {
    "input": ("input_snapshot_invalid", "The persisted forecast inputs are unavailable or invalid."),
    "detection": ("detection_failed", "Detection could not complete."),
    "forecast": ("forecast_failed", "Wildfire forecast generation could not complete."),
    "planner": ("planner_failed", "Forecast-wide network analysis could not complete."),
    "validation": ("artifact_validation_failed", "The forecast artifacts failed validation."),
    "publication": ("publication_failed", "The validated forecast could not be published."),
}


class WorkerUnavailable(Exception):
    pass


def _retryable(error: sqlite3.Error) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    return code is not None and (code & 0xFF) in RETRYABLE_SQLITE_CODES


class ForecastOrchestrator:
    def __init__(
        self, repository: ForecastRepository, publisher: ForecastPublisher, engines: Engines, *,
        evacuation_preview_margin_s: float | None = None,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.engines = engines
        self.evacuation_preview_margin_s = evacuation_preview_margin_s
        self._wake = Event()
        self._stop = Event()
        self._worker_failed = Event()
        self._integrity_lock = Lock()
        self._worker: Thread | None = None
        self._failure_to_record: tuple[str, str, str] | None = None

    def start(self) -> None:
        self.recover()
        self._stop.clear()
        self._worker_failed.clear()
        self._worker = Thread(target=self._work, name="forecast-worker")
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._worker is not None:
            self._worker.join()
            self._worker = None

    def enqueue(self, incident_id: str, scenario: ScenarioDefinition, request: StartForecast) -> ForecastAccepted:
        forecast_id = f"forecast_{uuid4().hex}"
        snapshot = make_snapshot(scenario, request, forecast_id)
        if self.evacuation_preview_margin_s is not None:
            snapshot.evacuation_preview_margin_s = self.evacuation_preview_margin_s
        if self._worker_failed.is_set():
            raise WorkerUnavailable("Forecast processing is unavailable.")
        self.repository.enqueue(forecast_id, incident_id, request, snapshot)
        self._wake.set()
        return ForecastAccepted(forecast_id=forecast_id, status="pending")

    def status(self, forecast_id: str) -> ForecastStatus | None:
        job = self.repository.get(forecast_id)
        if job is None:
            return None
        fields = {"forecast_id": job.forecast_id, "incident_id": job.incident_id, "created_at": job.created_at}
        if job.status in ("pending", "running"):
            return ForecastInProgress(**fields, status=job.status)
        if job.status == "failed":
            return ForecastFailed(
                **fields, status="failed", error=ErrorDetail(code=job.error_code, message=job.error_message),
            )
        if job.integrity_failed_at or not self._publication_intact(job.forecast_id, job.receipt_json):
            if not job.integrity_failed_at:
                self._record_corruption(job.forecast_id)
            return ForecastFailed(**fields, status="failed", error=INTEGRITY_ERROR)
        return ForecastCompleted(**fields, status="completed", manifest_url=job.manifest_url)

    def _publication_intact(self, forecast_id: str, receipt_json: str | None) -> bool:
        return self.publisher.verified(forecast_id, receipt_json) and self.repository.road_clock_intact(forecast_id)

    def _record_corruption(self, forecast_id: str) -> None:
        # Serialize integrity decisions within this process. The database guards against a concurrent completion.
        with self._integrity_lock:
            damaged_predecessors = []
            fallback = None
            for candidate, receipt in self.repository.fallback_candidates(forecast_id):
                if self._publication_intact(candidate, receipt):
                    fallback = candidate
                    break
                damaged_predecessors.append(candidate)
            marked = self.repository.record_integrity_failure(forecast_id, damaged_predecessors, fallback)
        for damaged_id in marked:
            logger.error("Forecast %s failed its publication integrity check", damaged_id)
            self._quarantine(damaged_id)

    def _quarantine(self, forecast_id: str) -> None:
        try:
            self.publisher.quarantine(forecast_id)
        except (OSError, ValueError):
            logger.exception("Could not quarantine known invalid forecast directory %s", forecast_id)

    def recover(self, *, include_completed: bool = True) -> None:
        self._flush_failure()
        for job in self.repository.recovery_jobs(include_completed=include_completed):
            if job.status == "running":
                self._reconcile_running(job)
            elif not self._publication_intact(job.forecast_id, job.receipt_json):
                self._record_corruption(job.forecast_id)

    def _reconcile_running(self, job: ForecastJob) -> None:
        if self._publication_intact(job.forecast_id, job.receipt_json):
            self.repository.complete(job.forecast_id, f"/data/forecasts/{job.forecast_id}/manifest.json")
            return
        if job.receipt_json is not None:
            self._quarantine(job.forecast_id)
        self.repository.fail(
            job.forecast_id, "job_interrupted",
            "Forecast processing was interrupted before a valid publication was confirmed.",
        )

    def _flush_failure(self) -> None:
        if self._failure_to_record is None:
            return
        forecast_id, code, message = self._failure_to_record
        job = self.repository.get(forecast_id)
        # A failing call may have committed before reporting the error.
        if job is None or job.status != "failed":
            self.repository.fail(forecast_id, code, message)
        self._failure_to_record = None

    def _work(self) -> None:
        failures = 0
        try:
            while not self._stop.is_set():
                self._wake.clear()
                try:
                    if failures:
                        self.recover(include_completed=False)
                    if self._stop.is_set():
                        break
                    worked = self.run_next()
                except sqlite3.Error as error:
                    if not _retryable(error):
                        raise
                    failures += 1
                    if failures <= len(DB_RETRY_DELAYS):
                        logger.warning("Forecast worker lost SQLite access. Retrying reconciliation.", exc_info=True)
                        self._stop.wait(DB_RETRY_DELAYS[failures - 1])
                    else:
                        if failures == len(DB_RETRY_DELAYS) + 1:
                            logger.error(
                                "Forecast worker exhausted SQLite retries. Queue processing is paused; "
                                "reconciliation will resume when SQLite is available.",
                                exc_info=True,
                            )
                        self._stop.wait(DB_RECHECK_INTERVAL)
                    continue
                if failures:
                    logger.info("Forecast worker resumed after SQLite reconciliation.")
                    failures = 0
                if not worked:
                    self._wake.wait()
        except Exception:
            self._worker_failed.set()
            logger.critical("Forecast worker stopped on an unrecoverable error. Restart is required.", exc_info=True)

    def run_next(self) -> bool:
        job = self.repository.claim()
        if job is None:
            return False
        failure = self._execute(job)
        if failure is not None:
            self._failure_to_record = (job.forecast_id, *failure)
            self._flush_failure()
        else:
            publication = self.repository.get(job.forecast_id)
            if publication is None:
                raise InvalidTransition("The published forecast transaction has no job record.")
            self._reconcile_running(publication)
        return True

    def _execute(self, job: ForecastJob) -> tuple[str, str] | None:
        forecast_id = job.forecast_id
        stage = "input"
        try:
            request = StartForecast.model_validate_json(job.request_json)
            snapshot = ForecastSnapshot.model_validate_json(job.snapshot_json)
            inputs = snapshot.inputs
            if (
                inputs.scenario_id != job.scenario_id
                or inputs.forecast_reference_time != request.forecast_reference_time
                or inputs.wind.valid_at != request.forecast_reference_time
            ):
                raise ValueError("Job metadata differs from the input snapshot.")
            snapshot.check_rasters()

            detect, forecast, plan = self.engines.detection, self.engines.forecast, self.engines.planner
            if detect is None or forecast is None or plan is None:
                return "engine_unavailable", "The mathematical forecast engines are not available yet."
            config = ForecastConfig(request.forecast_reference_time, request.forecast_horizon_s, request.forecast_step_s)
            preview_margin = snapshot.evacuation_preview_margin_s
            publication = Publication(
                forecast_id, job.incident_id, job.scenario_id, job.created_at, config,
                deadline_snapshot=snapshot if preview_margin is not None else None,
            )
            stage = "detection"
            try:
                detection = detect(inputs, snapshot.initial, config.reference_time)
            except DetectionError as error:
                logger.info("Forecast %s could not complete detection: %s", forecast_id, error.code)
                return error.code, error.public_message
            if any(
                item.observation_type != "burned_area" or item not in inputs.observations
                for item in detection.burned_observations
            ):
                raise ValueError("Detection returned unsupported burned-area evidence.")

            stage = "forecast"
            self.repository.advance(forecast_id, stage)
            modeled = forecast(detection, inputs, config)
            if modeled.metadata is not None:
                self.repository.record_science(forecast_id, json.dumps({
                    "model_name": modeled.model_name,
                    "model_version": modeled.model_version,
                    "reference_time": utc(modeled.reference_time),
                    "horizon_s": modeled.horizon_s,
                    "metric_crs": modeled.metric_crs,
                    "scenario_bounds": modeled.bounds,
                    "limitations": tuple(dict.fromkeys((*detection.limitations, *modeled.limitations))),
                    "metadata": asdict(modeled.metadata),
                }, default=_scientific_json, allow_nan=False, sort_keys=True))

            stage = "planner"
            self.repository.advance(forecast_id, stage)
            destinations = tuple(item for item in snapshot.destinations if eligible_destination(item, inputs.scenario_type))
            plan_result = plan(modeled, inputs.road_network, destinations, config)
            if plan_result.road_clock_metadata is not None:
                if modeled.metadata is None:
                    raise ValueError("The private Road Clock requires its forecast model metadata.")
                self.repository.record_road_clock(forecast_id, RoadClockRecord(
                    modeled.reference_time, modeled.horizon_s, modeled.metadata.model,
                    plan_result.road_clock, plan_result.road_clock_metadata,
                ))
            if preview_margin is not None:
                if plan_result.road_clock_metadata is None:
                    raise ValueError("Evacuation deadlines require a sealed Road Clock result.")
                graph = inputs.road_network
                goals, unresolved = bind_destinations(snapshot.destinations, unique_nodes(graph), inputs.scenario_type)
                plan_result = replace(plan_result, deadlines=latest_departures(
                    graph, plan_result.road_clock, set(goals), config.reference_time, config.horizon_s,
                    preview_margin, unresolved_goals=unresolved,
                ))

            stage = "validation"
            self.repository.advance(forecast_id, stage)
            artifacts = build_artifacts(publication, snapshot, detection, modeled, plan_result)
            with self.publisher.stage(publication, artifacts) as staged:
                stage = "publication"
                self.repository.record_publication(forecast_id, staged.receipt)
                self.publisher.publish(forecast_id, staged)
        except (sqlite3.Error, InvalidTransition):
            raise
        except ForecastError as error:
            logger.info("Forecast %s could not complete %s: %s", forecast_id, stage, error.code)
            return error.code, error.public_message
        except Exception:
            logger.exception("Forecast %s failed during %s", forecast_id, stage)
            return STAGE_ERRORS[stage]
        return None


def _scientific_json(value: object) -> str:
    if isinstance(value, datetime):
        return utc(value)
    raise TypeError(f"Unsupported scientific metadata value: {type(value).__name__}")
