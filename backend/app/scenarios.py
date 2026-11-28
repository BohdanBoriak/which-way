import logging
from importlib.resources import files
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, model_validator

from app.geodata.models import (
    Bounds,
    EntityId,
    HazardInputs,
    ObservationOption,
    Point,
    ScenarioType,
    SourceSummary,
    Text,
    UtcTime,
    contains,
)


logger = logging.getLogger(__name__)


class DemonstrationStart(BaseModel):
    id: EntityId
    name: Text
    position: Point
    provenance: Literal["synthetic"]


class Destination(BaseModel):
    destination_id: EntityId
    name: Text
    position: Point
    source: EntityId
    provenance: Literal["observed", "synthetic"]
    verification_status: Literal["demonstration", "unverified", "officially_verified"]

    @model_validator(mode="after")
    def check_verification(self) -> "Destination":
        if (self.provenance == "synthetic") != (self.verification_status == "demonstration"):
            raise ValueError("Synthetic destinations require demonstration verification status")
        return self


class ScenarioSummary(BaseModel):
    scenario_id: EntityId
    name: Text
    description: Text
    hazard_type: Literal["wildfire"]
    scenario_type: ScenarioType
    bounds: Bounds
    reference_time: UtcTime
    data_sources: tuple[SourceSummary, ...]


class ScenarioDetail(ScenarioSummary):
    initial_observations: tuple[ObservationOption, ...]
    demonstration_start_positions: tuple[DemonstrationStart, ...]
    evacuation_points: tuple[Destination, ...]


class ScenarioDefinition(BaseModel):
    name: Text
    description: Text
    inputs: HazardInputs
    demonstration_start_positions: tuple[DemonstrationStart, ...]
    evacuation_points: tuple[Destination, ...]

    @model_validator(mode="after")
    def check_locations(self) -> "ScenarioDefinition":
        source_ids = {source.source_id for source in self.inputs.sources}
        for location in (*self.demonstration_start_positions, *self.evacuation_points):
            if not contains(self.inputs.bounds, location.position.coordinates):
                raise ValueError("Scenario location lies outside its bounds")
        if not {destination.source for destination in self.evacuation_points} <= source_ids:
            raise ValueError("Destination refers to an unknown source")
        return self

    def detail(self) -> ScenarioDetail:
        inputs = self.inputs
        return ScenarioDetail(
            scenario_id=inputs.scenario_id,
            name=self.name,
            description=self.description,
            hazard_type="wildfire",
            scenario_type=inputs.scenario_type,
            bounds=inputs.bounds,
            reference_time=inputs.forecast_reference_time,
            data_sources=tuple(
                SourceSummary(
                    source_id=source.source_id,
                    name=source.name,
                    dataset_reference=source.dataset_reference,
                    provenance=source.provenance,
                )
                for source in inputs.sources
                if source.provenance in {"observed", "synthetic"}
            ),
            initial_observations=tuple(
                ObservationOption(
                    observation_id=obs.observation_id,
                    source_id=obs.source_id,
                    observed_at=obs.observed_at,
                    received_at=obs.received_at,
                )
                for obs in inputs.observations
                if obs.received_at is not None
            ),
            demonstration_start_positions=self.demonstration_start_positions,
            evacuation_points=self.evacuation_points,
        )


def load_demo() -> ScenarioDefinition:
    return ScenarioDefinition.model_validate_json(files("app.geodata").joinpath("demo.json").read_bytes())


HISTORICAL_ID = "scenario_emsr435"
# Current scenarios built on demand from live detections (app/live_scenarios.py), persisted in private storage.
LIVE_DIRECTORY = "live_scenarios"
LIVE_PREFIX = "scenario_live_"


def load_bundled_historical() -> ScenarioDefinition | None:
    """Load the bundled EMSR435 replay that ships as a package resource (see scripts/build_emsr435.py)."""
    try:
        scenario = ScenarioDefinition.model_validate_json(
            files("app.geodata").joinpath("emsr435", "scenario.json").read_bytes()
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        logger.warning("Skipping invalid bundled EMSR435 scenario: %s", error)
        return None
    if scenario.inputs.scenario_id != HISTORICAL_ID or scenario.inputs.scenario_type != "historical":
        logger.warning("Skipping bundled EMSR435 scenario with unexpected identity")
        return None
    return scenario


def load_scenarios(storage: Path) -> dict[str, ScenarioDefinition]:
    demo = load_demo()
    scenarios = {demo.inputs.scenario_id: demo}
    bundled = load_bundled_historical()
    if bundled is not None:
        scenarios[HISTORICAL_ID] = bundled
    # A privately prepared bundle overrides the packaged one when it validates.
    historical_path = storage / "prepared" / "emsr435" / "scenario.json"
    try:
        historical = ScenarioDefinition.model_validate_json(historical_path.read_bytes())
        if historical.inputs.scenario_id != HISTORICAL_ID or historical.inputs.scenario_type != "historical":
            raise ValueError("Expected the historical EMSR435 scenario")
        for layer in (historical.inputs.terrain, historical.inputs.land_cover):
            if layer is not None:
                path = (historical_path.parent / layer.path).resolve()
                if not path.is_relative_to(storage.resolve()) or not path.is_file():
                    raise ValueError("Prepared spatial layer is missing from private storage")
                layer.path = path
        scenarios[historical.inputs.scenario_id] = historical
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        logger.warning("Skipping incomplete or invalid EMSR435 scenario: %s", error)
    scenarios.update(load_live_scenarios(storage))
    return scenarios


def load_live_scenarios(storage: Path) -> dict[str, ScenarioDefinition]:
    """Load persisted live scenarios. Files that do not validate or do not match their name are skipped."""
    found: dict[str, ScenarioDefinition] = {}
    folder = storage / LIVE_DIRECTORY
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob(f"{LIVE_PREFIX}*.json")):
        try:
            scenario = ScenarioDefinition.model_validate_json(path.read_bytes())
        except (OSError, ValueError) as error:
            logger.warning("Skipping invalid live scenario %s: %s", path.name, type(error).__name__)
            continue
        inputs = scenario.inputs
        if inputs.scenario_type != "current" or inputs.scenario_id != path.stem or inputs.terrain or inputs.land_cover:
            logger.warning("Skipping live scenario %s with unexpected identity", path.name)
            continue
        found[inputs.scenario_id] = scenario
    return found


def load_hazard_inputs(scenario_id: str, storage: Path) -> HazardInputs:
    scenario = load_scenarios(storage).get(scenario_id)
    if scenario is None:
        raise FileNotFoundError(f"Prepared inputs are unavailable for {scenario_id}")
    return scenario.inputs
