"""Public live guidance: turn the live detection nearest to a citizen's point into a published forecast for routing.

The flow reuses an existing live incident whose area covers both the point and the detection and whose completed
forecast is still valid. Otherwise it builds one live scenario that covers both, creates an incident and starts the
forecast. Builds are serialized per process and limited per hour. The response names the incident and forecast for
the public route request; it never states that a place or route is safe.
"""

import asyncio
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ValidationError

from app.forecasts.models import CatalogObservation, StartForecast
from app.geodata.models import EntityId, Point, UtcTime, contains
from app.live_scenarios import (
    LiveScenarioBuilder, LiveScenarioError, LiveScenarioRegistry, LivePosition, _metres, select_hotspots,
)
from app.scenarios import LIVE_PREFIX, ScenarioDefinition


logger = logging.getLogger(__name__)

MAX_RADIUS_M = 30000.0
HORIZON_S = 10800
STEP_S = 1800
MIN_REMAINING = timedelta(minutes=30)
# Keep the point a little inside a reused area so the road graph (trimmed near the edge) can still attach it.
EDGE_MARGIN_DEG = 0.01
# One request waits at most this long in total (behind the proxy's 60 s read timeout); a forecast still running
# afterwards is reported as pending with its ids so the client can poll it.
REQUEST_BUDGET_S = 50.0
# Time kept back from the downloads for registering the scenario, starting the forecast and answering.
BUILD_RESERVE_S = 5.0
POLL_S = 0.5
LIMITATIONS = (
    "Experimental decision-support prototype. Follow official emergency instructions.",
    "Current event from live satellite data: a NASA FIRMS hotspot is a heat signal, not a confirmed wildfire or perimeter.",
    "The forecast uses uncalibrated literature spread rates and one model wind value for the whole area.",
    "Destinations are real places that are not verified as safe or open. A route is not a guarantee of safety.",
)

GuidanceStatus = Literal["ready", "pending", "no_live_hotspot", "no_nearby_threat", "unavailable"]
GuidanceReason = Literal[
    "live_observations_disabled", "provider_unavailable", "build_limit", "busy", "road_data_unavailable",
    "weather_data_unavailable", "no_live_road_network", "no_live_destinations", "live_scenario_limit",
    "invalid_live_inputs", "forecast_failed", "forecast_worker_unavailable",
]


def threat_radius_m() -> float:
    """Distance from the position to the nearest eligible detection within which live guidance builds a route.

    Guards against false triggers: a detection farther away does not warrant an evacuation route now.
    """
    value = float(os.environ.get("WHICH_WAY_LIVE_GUIDANCE_THREAT_RADIUS_M", "3000"))
    if not (value == value and 100 <= value <= MAX_RADIUS_M):
        raise ValueError("WHICH_WAY_LIVE_GUIDANCE_THREAT_RADIUS_M requires 100 to 30000 metres.")
    return value


def builds_per_hour() -> int:
    value = int(os.environ.get("WHICH_WAY_LIVE_GUIDANCE_BUILDS_PER_HOUR", "20"))
    if not 0 <= value <= 1000:
        raise ValueError("WHICH_WAY_LIVE_GUIDANCE_BUILDS_PER_HOUR requires 0 to 1000 builds.")
    return value


class LiveGuidanceRequest(BaseModel, extra="forbid"):
    position: LivePosition


class GuidanceHotspot(BaseModel):
    position: Point
    source_id: EntityId
    observed_at: UtcTime
    confidence: Literal["nominal", "high"]
    frp_mw: float | None


class LiveGuidance(BaseModel):
    status: GuidanceStatus
    reason: GuidanceReason | None
    scenario_id: EntityId | None
    incident_id: EntityId | None
    forecast_id: EntityId | None
    hotspot: GuidanceHotspot | None
    distance_m: float | None
    reused: bool
    limitations: tuple[str, ...]
    threat_radius_m: float | None = None


Window = Callable[[str], tuple[datetime, datetime] | None]


class LiveGuidanceService:
    def __init__(
        self, *, provider, builder: LiveScenarioBuilder, registry: LiveScenarioRegistry,
        scenes: dict[str, ScenarioDefinition], store, orchestrator, window: Window, radius_m: float,
        max_builds_per_hour: int, threat_radius: float | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        budget_s: float = REQUEST_BUDGET_S,
    ) -> None:
        self.provider = provider
        self.builder = builder
        self.registry = registry
        self.scenes = scenes
        self.store = store
        self.orchestrator = orchestrator
        self.window = window
        self.radius_m = min(radius_m, MAX_RADIUS_M)
        self.threat_radius = threat_radius_m() if threat_radius is None else threat_radius
        self.max_builds = max_builds_per_hour
        self.clock = clock
        self.budget_s = budget_s
        self.builds: deque[float] = deque()
        self.lock: asyncio.Lock | None = None
        # Forecasts started by this service that may still be running: (scenario_id, incident_id, forecast_id).
        self.inflight: set[tuple[str, str, str]] = set()

    def _result(self, status: GuidanceStatus, reason: GuidanceReason | None = None, **fields) -> LiveGuidance:
        values = {
            "scenario_id": None, "incident_id": None, "forecast_id": None, "hotspot": None, "distance_m": None,
            "reused": False, **fields,
        }
        return LiveGuidance(status=status, reason=reason, limitations=LIMITATIONS, threat_radius_m=self.threat_radius, **values)

    def _covers(self, scenario: ScenarioDefinition, *positions: tuple[float, float]) -> bool:
        west, south, east, north = scenario.inputs.bounds
        inner = (west + EDGE_MARGIN_DEG, south + EDGE_MARGIN_DEG, east - EDGE_MARGIN_DEG, north - EDGE_MARGIN_DEG)
        return inner[0] < inner[2] and inner[1] < inner[3] and all(contains(inner, item) for item in positions)

    def _reusable(self, position, hotspot) -> dict | None:
        """An active live incident covering both points with a completed, unexpired or still running forecast."""
        now = self.clock()
        pending = None
        for incident in self.store.list_active():
            scenario = self.scenes.get(incident.scenario_id)
            if scenario is None or not incident.scenario_id.startswith(LIVE_PREFIX):
                continue
            if not self._covers(scenario, position, hotspot):
                continue
            if incident.forecast_id is not None:
                status = self.orchestrator.status(incident.forecast_id)
                window = self.window(incident.forecast_id) if status is not None and status.status == "completed" else None
                if window is not None and window[0] <= now and now + MIN_REMAINING <= window[1]:
                    return {"status": "ready", "scenario_id": incident.scenario_id, "incident_id": incident.incident_id,
                            "forecast_id": incident.forecast_id}
        for scenario_id, incident_id, forecast_id in list(self.inflight):
            scenario = self.scenes.get(scenario_id)
            status = self.orchestrator.status(forecast_id)
            # A completed forecast is reachable through its active incident above; a failed one is not reusable.
            if scenario is None or status is None or status.status not in ("pending", "running"):
                self.inflight.discard((scenario_id, incident_id, forecast_id))
                continue
            if self._covers(scenario, position, hotspot):
                pending = {"status": "pending", "scenario_id": scenario_id, "incident_id": incident_id, "forecast_id": forecast_id}
        return pending

    def _allow_build(self) -> bool:
        now = time.monotonic()
        while self.builds and now - self.builds[0] > 3600:
            self.builds.popleft()
        if len(self.builds) >= self.max_builds:
            return False
        self.builds.append(now)
        return True

    async def guide(self, position: tuple[float, float]) -> LiveGuidance:
        deadline = time.monotonic() + self.budget_s
        if self.lock is None:
            self.lock = asyncio.Lock()
        if self.provider is None:
            return self._result("unavailable", "live_observations_disabled")
        try:
            snapshots = await run_in_threadpool(self.provider.snapshots)
            selection = select_hotspots(snapshots, position, self.clock(), self.radius_m)
        except LiveScenarioError as error:
            if error.code == "no_live_hotspot":
                return self._result("no_live_hotspot")
            return self._result("unavailable", "provider_unavailable")
        except Exception as error:  # noqa: BLE001 - a provider failure is an explicit unavailable result
            logger.warning("Live guidance could not read live fires: %s", type(error).__name__)
            return self._result("unavailable", "provider_unavailable")
        anchor = selection.anchor
        spot = (anchor.longitude, anchor.latitude)
        context = {
            "hotspot": GuidanceHotspot(
                position=Point(type="Point", coordinates=spot), source_id=anchor.source_id,
                observed_at=anchor.observed_at, confidence=anchor.confidence, frp_mw=anchor.frp_mw,
            ),
            "distance_m": round(_metres(position, spot)),
        }
        if context["distance_m"] > self.threat_radius:
            # False-trigger guard: no eligible detection close enough to warrant an evacuation route. Nothing is built.
            return self._result("no_nearby_threat", **context)
        found = await run_in_threadpool(self._reusable, position, spot)
        if found is not None:
            return await self._finish(found, context, deadline, reused=True)
        try:
            await asyncio.wait_for(self.lock.acquire(), max(0.1, deadline - time.monotonic()))
        except TimeoutError:
            return self._result("unavailable", "busy", **context)
        # The lock covers only the reuse check, the build and the forecast start; polling happens after release so a
        # running forecast does not hold up other areas until this request's deadline.
        try:
            found = await run_in_threadpool(self._reusable, position, spot)
            if found is not None:
                reused = True
            else:
                reused = False
                found = await self._build_locked(snapshots, position, context, deadline - BUILD_RESERVE_S)
                if isinstance(found, LiveGuidance):
                    return found
        finally:
            self.lock.release()
        return await self._finish(found, context, deadline, reused=reused)

    async def _build_locked(self, snapshots, position, context: dict, downloads_by: float) -> dict | LiveGuidance:
        """Build, register and start a forecast (caller holds the lock). Returns the pending ids or an outcome.

        The catalog limit is checked (old scenarios pruned) before any download; downloads end by downloads_by.
        """
        try:
            await run_in_threadpool(self.registry.ensure_capacity)
        except Exception as error:  # noqa: BLE001 - the limit, or a prune that could not delete a file
            if not isinstance(error, LiveScenarioError):
                logger.warning("Live scenario pruning failed: %s", type(error).__name__)
            return self._result("unavailable", "live_scenario_limit", **context)
        if not self._allow_build():
            return self._result("unavailable", "build_limit", **context)
        try:
            scenario = await run_in_threadpool(
                self.builder.build, snapshots, position, radius_m=self.radius_m, include_position=True,
                deadline=downloads_by,
            )
            await run_in_threadpool(self.registry.register, scenario)
        except LiveScenarioError as error:
            if error.code == "live_area_too_large":
                raise
            reason = error.code if error.code in GuidanceReason.__args__ else "provider_unavailable"
            return self._result("unavailable", reason, **context)
        except (ValidationError, ValueError) as error:
            # Only the type: validation messages can quote input values derived from the position.
            logger.warning("Live guidance inputs failed validation: %s", type(error).__name__)
            return self._result("unavailable", "invalid_live_inputs", **context)
        except Exception as error:  # noqa: BLE001 - an unexpected build failure is an explicit unavailable result
            logger.warning("Live guidance could not build a live scenario: %s", type(error).__name__)
            return self._result("unavailable", "invalid_live_inputs", **context)
        inputs = scenario.inputs
        seed = inputs.observations[0]  # newest acquisition first
        command = StartForecast(
            initial_observation=CatalogObservation(
                kind="catalog_observation", source_id=seed.source_id, observation_id=seed.observation_id,
            ),
            forecast_reference_time=inputs.forecast_reference_time, forecast_horizon_s=HORIZON_S, forecast_step_s=STEP_S,
        )
        try:
            incident = await run_in_threadpool(self.store.create, inputs.scenario_id)
            accepted = await run_in_threadpool(self.orchestrator.enqueue, incident.incident_id, scenario, command)
        except Exception as error:  # noqa: BLE001 - a worker failure is an explicit unavailable result
            logger.warning("Live guidance could not start a forecast: %s", type(error).__name__)
            return self._result("unavailable", "forecast_worker_unavailable", **context)
        self.inflight.add((inputs.scenario_id, incident.incident_id, accepted.forecast_id))
        return {"status": "pending", "scenario_id": inputs.scenario_id, "incident_id": incident.incident_id,
                "forecast_id": accepted.forecast_id}

    async def _finish(self, found: dict, context: dict, deadline: float, *, reused: bool) -> LiveGuidance:
        """Wait until deadline for a pending forecast; report pending with its ids when it is still running."""
        ids = {key: found[key] for key in ("scenario_id", "incident_id", "forecast_id")}
        while found["status"] == "pending":
            status = self.orchestrator.status(ids["forecast_id"])
            if status is not None and status.status == "completed":
                return self._result("ready", **ids, **context, reused=reused)
            if status is None or status.status == "failed":
                return self._result("unavailable", "forecast_failed", **ids, **context, reused=reused)
            if time.monotonic() >= deadline:
                return self._result("pending", **ids, **context, reused=reused)
            await asyncio.sleep(POLL_S)
        return self._result("ready", **ids, **context, reused=reused)
