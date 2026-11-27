"""Validate repository fixtures with the development-only OpenAPI tooling."""

import json
from datetime import datetime, timedelta
from math import isclose
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate
from openapi_spec_validator.readers import read_from_filename
from referencing import Registry
from referencing.jsonschema import DRAFT202012


ROOT = Path(__file__).resolve().parent
MANIFEST_SCHEMAS = {
    "1.0": "forecast-manifest.schema.json",
    "1.1": "forecast-manifest-1.1.schema.json",
}
EVACUATION_ROLES = {"evacuation_deadlines", "critical_roads"}
FORMATS = FormatChecker()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def validator(registry: Registry, reference: str) -> Draft202012Validator:
    return Draft202012Validator({"$ref": reference}, registry=registry, format_checker=FORMATS)


def schema_reference(name: str) -> str:
    return (ROOT / "schemas" / name).as_uri()


def pointer_part(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def check_http_fixtures(spec: dict, base_uri: str, registry: Registry) -> None:
    operations = {
        item[method]["operationId"]: (path, method, item, item[method])
        for path, item in spec["paths"].items()
        for method in ("get", "post")
        if method in item
    }
    fixtures = load_json(ROOT / "examples" / "api.json")
    assert fixtures["fixture_kind"] == "synthetic_test_data"
    cases = fixtures["cases"]
    assert {case["operation_id"] for case in cases.values()} == operations.keys()
    for name, case in cases.items():
        path, method, item, operation = operations[case["operation_id"]]
        path_pointer = "#/paths/" + pointer_part(path)
        prefix = path_pointer + "/" + method
        parameters = (
            (path_pointer, item.get("parameters", [])),
            (prefix, operation.get("parameters", [])),
        )
        required = set()
        values = case.get("parameters", {})
        for owner, records in parameters:
            for index, entry in enumerate(records):
                parameter_pointer = entry.get("$ref", f"{owner}/parameters/{index}")
                parameter = registry.resolver(base_uri).lookup(parameter_pointer).contents
                key = parameter["name"]
                if parameter["required"]:
                    required.add(key)
                if key in values:
                    validator(registry, base_uri + parameter_pointer + "/schema").validate(values[key])
        assert values.keys() >= required, name
        if "requestBody" in operation:
            ref = base_uri + prefix + "/requestBody/content/application~1json/schema"
            validator(registry, ref).validate(case["request"])
        if "status" in case:
            status = str(case["status"])
            response = operation["responses"][status]
            response_pointer = response.get("$ref", f"{prefix}/responses/{status}")
            ref = base_uri + response_pointer + "/content/application~1json/schema"
            validator(registry, ref).validate(case["response"])
    print(f"HTTP fixtures: {len(cases)} cases across {len(operations)} operations")


def check_evaluation_time(layer: dict, start: datetime, end: datetime) -> None:
    epoch = layer.get("evaluation_time")
    if epoch is not None:
        assert start <= datetime.fromisoformat(epoch) <= end, epoch


def check_polygon_rings(geometry: dict) -> None:
    kind, coordinates = geometry["type"], geometry["coordinates"]
    if kind not in {"Polygon", "MultiPolygon"}:
        return
    polygons = [coordinates] if kind == "Polygon" else coordinates
    for polygon in polygons:
        for position, ring in enumerate(polygon):
            assert ring[0] == ring[-1], ring
            signed_area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:]))
            assert signed_area > 0 if position == 0 else signed_area < 0, ring


def check_forecast(folder: Path, registry: Registry) -> str:
    manifest = load_json(folder / "manifest.json")
    version = manifest["schema_version"]
    manifest_validator = validator(registry, schema_reference(MANIFEST_SCHEMAS[version]))
    manifest_validator.validate(manifest)
    start = datetime.fromisoformat(manifest["forecast_reference_time"])
    horizon = manifest["forecast_horizon_s"]
    step = manifest["forecast_step_s"]
    end = start + timedelta(seconds=horizon)
    assert horizon % step == 0, folder
    forecast_id = manifest["forecast_id"]
    assert folder.name == forecast_id, folder
    source_ids = {source["source_id"] for source in manifest["sources"]}
    assert len(source_ids) == len(manifest["sources"]), folder
    for source in manifest["sources"]:
        assert datetime.fromisoformat(source["observed_at"]) <= datetime.fromisoformat(source["received_at"]) <= start, source
    files = {"manifest.json"}
    layer_ids = set()
    roles = set()

    def read_artifact(url: str) -> dict:
        prefix = f"/data/forecasts/{forecast_id}/"
        assert url.startswith(prefix), url
        filename = url.removeprefix(prefix)
        assert Path(filename).name == filename and filename not in files, url
        files.add(filename)
        return load_json(folder / filename)

    road_snapshot = None
    impacts = []
    for layer in manifest["layers"]:
        role = layer["role"]
        assert role not in roles and layer["id"] not in layer_ids, layer
        assert set(layer["source_ids"]) <= source_ids, layer
        roles.add(role)
        layer_ids.add(layer["id"])
        temporal = layer.get("temporal", {})
        check_evaluation_time(temporal, start, end)
        collection = read_artifact(layer["url"])
        geojson = "evacuation-layers.schema.json" if role in EVACUATION_ROLES else "geojson.schema.json"
        validator(registry, schema_reference(geojson)).validate(collection)
        assert collection["forecast_id"] == forecast_id and collection["role"] == role, layer
        feature_ids = set()
        for item in collection["features"]:
            props = item["properties"]
            check_polygon_rings(item["geometry"])
            assert props.get("forecast_id", forecast_id) == forecast_id, props
            assert props["provenance"] in layer["provenance"], props
            if role == "observations":
                assert props["source_id"] in layer["source_ids"], props
                assert datetime.fromisoformat(props["observed_at"]) <= datetime.fromisoformat(props["received_at"]) <= start, props
            elif role == "hazard_forecast":
                offset = props["offset_s"]
                assert 0 <= offset <= horizon and offset % step == 0, props
                assert datetime.fromisoformat(props["valid_at"]) == start + timedelta(seconds=offset), props
            elif role == "road_clock" and props["availability_status"] == "predicted_affected":
                arrival = datetime.fromisoformat(props["hazard_arrival_time"])
                assert start < arrival <= end and arrival == start + timedelta(seconds=props["seconds_to_hazard"]), props
            elif role == "evacuation_deadlines" and props["latest_departure_time"] is not None:
                assert start <= datetime.fromisoformat(props["latest_departure_time"]) <= end, props
            elif role == "critical_roads":
                impacts.append(sum(props[key] for key in (
                    "nodes_losing_connectivity", "nodes_missing_deadline", "nodes_newly_unknown"
                )))
            if role in EVACUATION_ROLES:
                feature_id = props["node_id"] if role == "evacuation_deadlines" else props["edge_id"]
                assert feature_id not in feature_ids, props
                feature_ids.add(feature_id)
        if role == "critical_roads":
            road_snapshot = temporal["evaluation_time"]

    if "analytics" in manifest:
        analytics = read_artifact(manifest["analytics"]["url"])
        validator(registry, schema_reference("evacuation-analytics.schema.json")).validate(analytics)
        assert analytics["forecast_id"] == forecast_id and set(analytics["source_ids"]) <= source_ids, folder
        if manifest["model"] is None:
            assert analytics["provenance"] == "synthetic", folder
        check_evaluation_time(analytics, start, end)
        reachable = analytics["route_found_count"]
        eligible = analytics["eligible_node_count"]
        assert eligible == reachable + analytics["no_route_count"] + analytics["insufficient_data_count"], analytics
        assert isclose(analytics["resilience_index"], reachable / eligible), analytics
        if road_snapshot is not None:
            assert road_snapshot == analytics["evaluation_time"] and all(count <= reachable for count in impacts), folder
    assert files == {path.name for path in folder.iterdir()}, folder

    if version == "1.1":
        base_layers = [layer for layer in manifest["layers"] if layer["role"] not in EVACUATION_ROLES]
        minimal = {**manifest, "layers": base_layers}
        minimal.pop("analytics", None)
        manifest_validator.validate(minimal)
        assert not validator(registry, schema_reference(MANIFEST_SCHEMAS["1.0"])).is_valid(manifest), folder
    return version


def main() -> None:
    spec, base_uri = read_from_filename(str(ROOT / "openapi.yaml"))
    validate(spec, base_uri=base_uri)
    resources = {base_uri: DRAFT202012.create_resource(spec)}
    for path in sorted((ROOT / "schemas").glob("*.json")):
        schema = load_json(path)
        Draft202012Validator.check_schema(schema)
        resources[path.as_uri()] = DRAFT202012.create_resource(schema)
    registry = Registry().with_resources(resources.items())

    check_http_fixtures(spec, base_uri, registry)
    bundles = sorted((ROOT / "examples" / "forecasts").glob("*/manifest.json"))
    assert {check_forecast(manifest.parent, registry) for manifest in bundles} == MANIFEST_SCHEMAS.keys()
    print(f"Artifact fixtures: {len(bundles)} bundles covering manifest 1.0 and 1.1")


if __name__ == "__main__":
    main()
