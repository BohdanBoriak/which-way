import logging
from threading import Event, Thread
from uuid import uuid4

from app.engines.contracts import Engines, ForecastConfig
from app.forecasts.artifacts import Publication, build_artifacts
from app.forecasts.models import (
    ErrorDetail, ForecastAccepted, ForecastCompleted, ForecastFailed, ForecastInProgress, ForecastSnapshot,
    ForecastStatus, StartForecast, make_snapshot,
)
from app.forecasts.publisher import ForecastPublisher
from app.forecasts.repository import ForecastJob, ForecastRepository
from app.scenarios import ScenarioDefinition


logger = logging.getLogger(__name__)
INTEGRITY_ERROR = ErrorDetail(code="artifact_integrity_error", message="The published forecast failed its integrity check.")
STAGE_ERRORS = {
    "input": ("input_snapshot_invalid", "The persisted forecast inputs are unavailable or invalid."),
    "detection": ("detection_failed", "Detection could not complete."),
    "forecast": ("forecast_failed", "Wildfire forecast generation could not complete."),
    "planner": ("planner_failed", "Forecast-wide network analysis could not complete."),
    "validation": ("artifact_validation_failed", "The forecast artifacts failed validation."),
    "publication": ("publication_failed", "The validated forecast could not be published."),
}


class ForecastOrchestrator:
    def __init__(self, repository: ForecastRepository, publisher: ForecastPublisher, engines: Engines) -> None:
        self.repository = repository
        self.publisher = publisher
        self.engines = engines
        self._wake = Event()
        self._stop = Event()
        self._worker: Thread | None = None

    def start(self) -> None:
        self.recover()
        self._stop.clear()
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
        if job.integrity_failed_at or not self.publisher.verified(job.forecast_id, job.receipt_json):
            if not job.integrity_failed_at:
                self._record_corruption(job.forecast_id)
            return ForecastFailed(**fields, status="failed", error=INTEGRITY_ERROR)
        return ForecastCompleted(**fields, status="completed", manifest_url=job.manifest_url)

    def _record_corruption(self, forecast_id: str) -> None:
        self.repository.record_integrity_failure(forecast_id)
        logger.error("Forecast %s failed its publication integrity check", forecast_id)
        self._quarantine(forecast_id)

    def _quarantine(self, forecast_id: str) -> None:
        try:
            self.publisher.quarantine(forecast_id)
        except (OSError, ValueError):
            logger.exception("Could not quarantine known invalid forecast directory %s", forecast_id)

    def recover(self) -> None:
        for job in self.repository.recovery_jobs():
            if self.publisher.verified(job.forecast_id, job.receipt_json):
                if job.status == "running":
                    self.repository.complete(job.forecast_id, f"/data/forecasts/{job.forecast_id}/manifest.json")
            elif job.status == "completed":
                self._record_corruption(job.forecast_id)
            else:
                if job.receipt_json is not None:
                    self._quarantine(job.forecast_id)
                self.repository.fail(
                    job.forecast_id, "job_interrupted",
                    "Forecast processing was interrupted before a valid publication was confirmed.",
                )

    def _work(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            if not self.run_next() and not self._stop.is_set():
                self._wake.wait()

    def run_next(self) -> bool:
        job = self.repository.claim()
        if job is None:
            return False
        self._execute(job)
        return True

    def _execute(self, job: ForecastJob) -> None:
        forecast_id = job.forecast_id
        stage = "input"
        published = False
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
                self.repository.fail(forecast_id, "engine_unavailable", "The mathematical forecast engines are not available yet.")
                return
            config = ForecastConfig(request.forecast_reference_time, request.forecast_horizon_s, request.forecast_step_s)
            publication = Publication(forecast_id, job.incident_id, job.scenario_id, job.created_at, config)
            stage = "detection"
            detection = detect(inputs, snapshot.initial, config.reference_time)
            if any(
                item.observation_type != "burned_area" or item not in inputs.observations
                for item in detection.burned_observations
            ):
                raise ValueError("Detection returned unsupported burned-area evidence.")

            stage = "forecast"
            self.repository.advance(forecast_id, stage)
            modeled = forecast(detection, inputs, config)

            stage = "planner"
            self.repository.advance(forecast_id, stage)
            destinations = tuple(
                item for item in snapshot.destinations
                if item.verification_status == "officially_verified"
                or (inputs.scenario_type == "synthetic" and item.verification_status == "demonstration")
            )
            plan_result = plan(modeled, inputs.road_network, destinations, config)

            stage = "validation"
            self.repository.advance(forecast_id, stage)
            artifacts = build_artifacts(publication, snapshot, detection, modeled, plan_result)
            with self.publisher.stage(publication, artifacts) as staged:
                stage = "publication"
                self.repository.record_publication(forecast_id, staged.receipt)
                self.publisher.publish(forecast_id, staged)
                published = True
            self.repository.complete(forecast_id, publication.url_prefix + "manifest.json")
        except Exception:
            logger.exception("Forecast %s failed during %s", forecast_id, stage)
            if not published:
                self.repository.fail(forecast_id, *STAGE_ERRORS[stage])
            # A published directory and its durable receipt are reconciled on startup.
