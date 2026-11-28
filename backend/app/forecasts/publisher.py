import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from app.engines.destinations import eligible_destination
from app.forecasts.artifacts import Artifact, Publication, twice_signed_ring_area
from app.geodata.models import Bounds, contains


IDENTIFIER = re.compile(r"[A-Za-z0-9_-]+")
GEOJSON_NAME = re.compile(r"[A-Za-z0-9_-]+\.geojson")
MANIFEST = "manifest.json"


class ArtifactValidationError(ValueError):
    pass


@dataclass
class StagedForecast:
    directory: Path
    receipt: dict[str, str]
    published: bool = False


@lru_cache(maxsize=1)
def _validators() -> dict[str, Draft202012Validator]:
    root = files("app.forecasts").joinpath("schemas")
    names = (
        "forecast-manifest.schema.json", "geojson.schema.json",
        "forecast-manifest-1.1.schema.json", "evacuation-layers.schema.json",
    )
    base = "https://which-way.invalid/schemas/"
    registry = Registry().with_resources(
        (base + name, DRAFT202012.create_resource(json.loads(root.joinpath(name).read_bytes())))
        for name in names
    )
    return {
        name: Draft202012Validator({"$ref": base + name}, registry=registry, format_checker=FormatChecker())
        for name in names
    }


def _link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _directory(path: Path, *, create: bool = False) -> Path:
    if _link(path):
        raise ArtifactValidationError("Artifact directories cannot be links.")
    if create:
        path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir():
        raise FileNotFoundError(path)
    return path


def _files(directory: Path) -> dict[str, Path]:
    result = {}
    for item in _directory(directory).iterdir():
        if (item.name != MANIFEST and not GEOJSON_NAME.fullmatch(item.name)) or _link(item) or not item.is_file():
            raise ArtifactValidationError("Only regular, allowlisted files may appear in a forecast bundle.")
        result[item.name] = item
    if MANIFEST not in result:
        raise ArtifactValidationError("The forecast manifest is missing.")
    return result


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check_clock(properties: dict, reference: datetime, horizon_s: int) -> None:
    arrival = properties["hazard_arrival_time"]
    if properties["availability_status"] == "predicted_affected":
        offset = properties["seconds_to_hazard"]
        if offset > horizon_s or datetime.fromisoformat(arrival) != reference + timedelta(seconds=offset):
            raise ArtifactValidationError("Predicted road arrival differs from the forecast clock.")
    elif properties["availability_status"] == "already_affected" and arrival is not None:
        if datetime.fromisoformat(arrival) > reference:
            raise ArtifactValidationError("An already affected road cannot have a future arrival.")


def _check_geometry(geometry: dict, bounds: Bounds) -> None:
    kind, coordinates = geometry["type"], geometry["coordinates"]
    if kind in ("Polygon", "MultiPolygon"):
        polygons = (coordinates,) if kind == "Polygon" else coordinates
        for polygon in polygons:
            for index, ring in enumerate(polygon):
                area = twice_signed_ring_area(ring)
                if ring[0] != ring[-1] or (area <= 0 if index == 0 else area >= 0):
                    raise ArtifactValidationError("Polygon rings must be closed and follow GeoJSON winding order.")
        positions = (position for polygon in polygons for ring in polygon for position in ring)
    else:
        positions = (coordinates,) if kind == "Point" else coordinates
    if not all(contains(bounds, position) for position in positions):
        raise ArtifactValidationError("Feature geometry is outside the forecast bounds.")


def _validate(directory: Path, publication: Publication) -> dict[str, str]:
    validators = _validators()
    paths = _files(directory)
    # Parse and fingerprint the same bytes, so the receipt attests what was validated.
    manifest_bytes = paths[MANIFEST].read_bytes()
    receipt = {MANIFEST: hashlib.sha256(manifest_bytes).hexdigest()}
    manifest = json.loads(manifest_bytes)
    version = publication.manifest_version
    manifest_schema = "forecast-manifest-1.1.schema.json" if version == "1.1" else "forecast-manifest.schema.json"
    validators[manifest_schema].validate(manifest)
    config = publication.config
    if (
        manifest["forecast_id"] != publication.forecast_id or manifest["incident_id"] != publication.incident_id
        or manifest["scenario_id"] != publication.scenario_id
        or datetime.fromisoformat(manifest["created_at"]) != datetime.fromisoformat(publication.created_at)
        or datetime.fromisoformat(manifest["forecast_reference_time"]) != config.reference_time
        or manifest["forecast_horizon_s"] != config.horizon_s or manifest["forecast_step_s"] != config.step_s
    ):
        raise ArtifactValidationError("Manifest identity or forecast times do not match the persisted job.")
    west, south, east, north = manifest["bounds"]
    if west >= east or south >= north:
        raise ArtifactValidationError("Forecast bounds must have positive extent.")
    deadline_snapshot = publication.deadline_snapshot
    node_positions = {}
    road_positions = {}
    destinations = {}
    if deadline_snapshot is not None:
        inputs = deadline_snapshot.inputs
        if inputs.scenario_type != manifest["scenario_type"] or tuple(manifest["bounds"]) != inputs.bounds:
            raise ArtifactValidationError("Manifest geography differs from the deadline snapshot.")
        node_positions = {node.node_id: node.position for node in inputs.road_network.nodes}
        road_positions = {edge.edge_id: edge.coordinates for edge in inputs.road_network.edges}
        destinations = {item.destination_id: item.model_dump(mode="json") for item in deadline_snapshot.destinations}
        by_role = {layer["role"]: layer for layer in manifest["layers"]}
        if (
            not {"road_clock", "evacuation_deadlines"} <= by_role.keys()
            or "critical_roads" in by_role or "analytics" in manifest
            or bool(destinations) != ("evacuation_points" in by_role)
        ):
            raise ArtifactValidationError("The preview requires Road Clock and evacuation deadlines.")
        deadline_layer = by_role["evacuation_deadlines"]
        road_layer = by_role["road_clock"]
        destination_sources = {
            item.source for item in deadline_snapshot.destinations if eligible_destination(item, inputs.scenario_type)
        }
        expected_provenance = ["synthetic" if inputs.scenario_type == "synthetic" else "modeled"]
        if (
            set(deadline_layer["source_ids"]) != (set(road_layer["source_ids"]) | destination_sources)
            or deadline_layer["provenance"] != expected_provenance or road_layer["provenance"] != expected_provenance
            or deadline_layer["url"] != publication.url_prefix + "evacuation-deadlines.geojson"
        ):
            raise ArtifactValidationError("The deadline layer source, provenance or URL differs from the preview profile.")
    source_ids = set()
    for source in manifest["sources"]:
        acquired = datetime.fromisoformat(source["observed_at"])
        available = datetime.fromisoformat(source["received_at"])
        if source["source_id"] in source_ids or not acquired <= available <= config.reference_time:
            raise ArtifactValidationError("A manifest source is duplicated or beyond the forecast cutoff.")
        source_ids.add(source["source_id"])

    roles, layer_ids = set(), set()
    for layer in manifest["layers"]:
        role, layer_id = layer["role"], layer["id"]
        if role in roles or layer_id in layer_ids or not set(layer["source_ids"]) <= source_ids:
            raise ArtifactValidationError("A layer has a duplicate identity or an unknown source.")
        roles.add(role)
        layer_ids.add(layer_id)
        url = layer["url"]
        name = url.removeprefix(publication.url_prefix)
        if url == name or name not in paths or name in receipt:
            raise ArtifactValidationError("Layer URLs must resolve to distinct files in this forecast.")
        encoded = paths[name].read_bytes()
        layer_data = json.loads(encoded)
        layer_schema = "evacuation-layers.schema.json" if role == "evacuation_deadlines" else "geojson.schema.json"
        validators[layer_schema].validate(layer_data)
        if layer_data["forecast_id"] != publication.forecast_id or layer_data["role"] != role:
            raise ArtifactValidationError("Layer forecast ID or role differs from the manifest.")
        identity_key = {
            "observations": "observation_id", "road_clock": "edge_id", "evacuation_points": "destination_id",
            "evacuation_deadlines": "node_id",
        }.get(role)
        feature_ids = set()
        for item in layer_data["features"]:
            props = item["properties"]
            _check_geometry(item["geometry"], (west, south, east, north))
            if props.get("forecast_id", publication.forecast_id) != publication.forecast_id:
                raise ArtifactValidationError("A feature belongs to a different forecast.")
            if props["provenance"] not in layer["provenance"]:
                raise ArtifactValidationError("A feature has provenance absent from its layer.")
            if identity_key is not None:
                feature_id = props[identity_key]
                if feature_id in feature_ids:
                    raise ArtifactValidationError("A layer has duplicate feature identifiers.")
                feature_ids.add(feature_id)
            if role == "observations":
                observed, received = (datetime.fromisoformat(props[key]) for key in ("observed_at", "received_at"))
                if props["source_id"] not in layer["source_ids"] or not observed <= received <= config.reference_time:
                    raise ArtifactValidationError("An observation source or its cutoff is invalid.")
            elif role == "hazard_forecast":
                offset = props["offset_s"]
                if (
                    offset > config.horizon_s or offset % config.step_s
                    or datetime.fromisoformat(props["valid_at"]) != config.reference_time + timedelta(seconds=offset)
                ):
                    raise ArtifactValidationError("A hazard frame is outside the agreed forecast grid.")
            elif role == "road_clock":
                _check_clock(props, config.reference_time, config.horizon_s)
                if road_positions and tuple(map(tuple, item["geometry"]["coordinates"])) != road_positions.get(props["edge_id"]):
                    raise ArtifactValidationError("A directed Road Clock geometry differs from the deadline snapshot.")
            elif role == "evacuation_deadlines":
                if tuple(item["geometry"]["coordinates"]) != node_positions.get(props["node_id"]):
                    raise ArtifactValidationError("A deadline node differs from the directed snapshot graph.")
                if props["latest_departure_time"] is not None:
                    departure = datetime.fromisoformat(props["latest_departure_time"])
                    if not config.reference_time <= departure <= config.reference_time + timedelta(seconds=config.horizon_s):
                        raise ArtifactValidationError("A deadline falls outside the forecast window.")
            elif role == "evacuation_points":
                if props["source"] not in layer["source_ids"]:
                    raise ArtifactValidationError("A destination source is absent from its layer.")
                if deadline_snapshot is not None and (
                    {**props, "position": item["geometry"]} != destinations.get(props["destination_id"])
                ):
                    raise ArtifactValidationError("A destination differs from the deadline snapshot.")
        if (role == "evacuation_deadlines" and feature_ids != node_positions.keys()) or (
            role == "road_clock" and road_positions and feature_ids != road_positions.keys()
        ) or (
            role == "evacuation_points" and deadline_snapshot is not None and feature_ids != destinations.keys()
        ):
            raise ArtifactValidationError("The preview layer does not cover the complete directed snapshot graph.")
        receipt[name] = hashlib.sha256(encoded).hexdigest()
    if paths.keys() != receipt.keys():
        raise ArtifactValidationError("The bundle contains files absent from its manifest.")
    return receipt


class ForecastPublisher:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, namespace: str, forecast_id: str, *, create: bool = False) -> Path:
        if not IDENTIFIER.fullmatch(forecast_id):
            raise ArtifactValidationError("Invalid forecast directory identifier.")
        root = _directory(self.root, create=create)
        return _directory(root / namespace, create=create) / forecast_id

    @contextmanager
    def stage(self, publication: Publication, artifacts: tuple[Artifact, ...]) -> Iterator[StagedForecast]:
        forecast_id = publication.forecast_id
        final = self._path("forecasts", forecast_id, create=True)
        if os.path.lexists(final):
            raise FileExistsError("A published forecast ID cannot be reused.")
        directory = self._path(".staging", forecast_id, create=True)
        directory.mkdir()
        staged = None
        try:
            seen = set()
            for artifact in artifacts:
                name = artifact.filename
                if name in seen or (name != MANIFEST and not GEOJSON_NAME.fullmatch(name)):
                    raise ArtifactValidationError("Duplicate or unsupported artifact filename.")
                seen.add(name)
                with (directory / name).open("x", encoding="utf-8", newline="\n") as stream:
                    json.dump(artifact.content, stream, ensure_ascii=False, allow_nan=False)
                    stream.write("\n")
            staged = StagedForecast(directory, _validate(directory, publication))
            yield staged
        finally:
            # Only remove the stage allocated by this invocation.
            if (staged is None or not staged.published) and directory.is_dir() and not _link(directory):
                shutil.rmtree(directory)

    def publish(self, forecast_id: str, staged: StagedForecast) -> None:
        final = self._path("forecasts", forecast_id)
        if staged.directory != self._path(".staging", forecast_id):
            raise ArtifactValidationError("The staging directory does not belong to this forecast.")
        if not self._matches(staged.directory, staged.receipt):
            raise ArtifactValidationError("Staged files changed after validation.")
        if os.path.lexists(final):
            raise FileExistsError("A published forecast ID cannot be reused.")
        staged.directory.rename(final)
        staged.published = True

    @staticmethod
    def _matches(path: Path, receipt: dict[str, str]) -> bool:
        actual = _files(path)
        return actual.keys() == receipt.keys() and all(_hash(file) == receipt[name] for name, file in actual.items())

    def verified(self, forecast_id: str, receipt_json: str | None) -> bool:
        if receipt_json is None:
            return False
        try:
            receipt = json.loads(receipt_json)
            return isinstance(receipt, dict) and self._matches(self._path("forecasts", forecast_id), receipt)
        except (OSError, ValueError):
            return False

    def quarantine(self, forecast_id: str) -> None:
        try:
            final = self._path("forecasts", forecast_id)
            if os.path.lexists(final):
                destination = self._path(".quarantine", f"{forecast_id}_{uuid4().hex}", create=True)
                final.rename(destination)
        except FileNotFoundError:
            return
