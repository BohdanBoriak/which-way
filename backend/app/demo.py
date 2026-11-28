"""Runtime discovery of the published training incident for the demonstration interface.

Only incidents from synthetic scenarios qualify. Discovery reads existing state and never creates incidents.
"""

import os
from collections.abc import Callable, Iterable
from typing import Literal

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.forecasts.models import ForecastStatus
from app.geodata.models import EntityId
from app.incidents import Incident
from app.scenarios import ScenarioDefinition


DemoReason = Literal[
    "not_configured", "configured_id_invalid", "configured_incident_not_found", "configured_incident_not_synthetic",
    "forecast_not_completed",
]
_ENTITY_ID = TypeAdapter(EntityId)


class DemoConfiguration(BaseModel):
    status: Literal["available", "unavailable"]
    reason: DemoReason | None
    demonstration_only: Literal[True]
    selection: Literal["configured", "latest_completed"]
    scenario_id: EntityId | None
    incident_id: EntityId | None
    forecast_id: EntityId | None
    manifest_url: str | None
    route_data_available: bool


def configured_demo_incident() -> str | None:
    value = os.environ.get("WHICH_WAY_DEMO_INCIDENT_ID", "").strip()
    return value or None


def _unavailable(reason: DemoReason, selection: Literal["configured", "latest_completed"]) -> DemoConfiguration:
    return DemoConfiguration(
        status="unavailable", reason=reason, demonstration_only=True, selection=selection, scenario_id=None,
        incident_id=None, forecast_id=None, manifest_url=None, route_data_available=False,
    )


def resolve_demo(
    configured: str | None, *, scenes: dict[str, ScenarioDefinition], active: Callable[[], Iterable[Incident]],
    get: Callable[[str], Incident | None], status: Callable[[str], ForecastStatus | None],
    route_data: Callable[[str], bool],
) -> DemoConfiguration:
    """Select a synthetic incident with a completed, integrity-checked forecast."""

    def usable(incident: Incident) -> DemoConfiguration | None:
        if incident.forecast_id is None:
            return None
        forecast = status(incident.forecast_id)
        if forecast is None or forecast.status != "completed":
            return None
        return DemoConfiguration(
            status="available", reason=None, demonstration_only=True,
            selection="configured" if configured else "latest_completed", scenario_id=incident.scenario_id,
            incident_id=incident.incident_id, forecast_id=incident.forecast_id, manifest_url=forecast.manifest_url,
            route_data_available=route_data(incident.forecast_id),
        )

    def synthetic(incident: Incident) -> bool:
        scenario = scenes.get(incident.scenario_id)
        return scenario is not None and scenario.inputs.scenario_type == "synthetic"

    if configured is not None:
        try:
            incident_id = _ENTITY_ID.validate_python(configured)
        except ValidationError:
            return _unavailable("configured_id_invalid", "configured")
        incident = get(incident_id)
        if incident is None:
            return _unavailable("configured_incident_not_found", "configured")
        if not synthetic(incident):
            return _unavailable("configured_incident_not_synthetic", "configured")
        return usable(incident) or _unavailable("forecast_not_completed", "configured")

    for incident in active():
        if synthetic(incident):
            found = usable(incident)
            if found is not None:
                return found
    return _unavailable("not_configured", "latest_completed")
