import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from httpx2 import Response
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.jsonschema import DRAFT202012


def _pointer_part(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


@pytest.fixture(scope="session")
def canonical_openapi():
    path = Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml"
    registry = Registry().with_resources(
        (schema.as_uri(), DRAFT202012.create_resource(json.loads(schema.read_bytes())))
        for schema in (path.parent / "schemas").glob("*.json")
    )
    return path.as_uri(), yaml.safe_load(path.read_text(encoding="utf-8")), registry


@pytest.fixture
def check_openapi(canonical_openapi):
    clients: dict[TestClient, dict] = {}
    formats = FormatChecker()

    def check(
        client: TestClient, response: Response, path: str, operation_id: str, *, request: dict | None = None,
    ) -> None:
        if client not in clients:
            clients[client] = client.get("/openapi.json").json()
        generated = ("https://which-way.invalid/openapi.json", clients[client], Registry())
        for base, spec, registry in (canonical_openapi, generated):
            method = response.request.method.lower()
            operation = spec["paths"][path][method]
            assert operation["operationId"] == operation_id
            status = str(response.status_code)
            owner = f"#/paths/{_pointer_part(path)}/{method}"
            responses = operation["responses"]
            response_key = status if status in responses else "default"
            response_pointer = responses[response_key].get("$ref", f"{owner}/responses/{response_key}")
            registry = registry.with_resource(base, DRAFT202012.create_resource(spec))
            media = "/content/application~1json/schema"
            Draft202012Validator(
                {"$ref": base + response_pointer + media}, registry=registry, format_checker=formats,
            ).validate(response.json())
            if request is not None:
                Draft202012Validator(
                    {"$ref": base + owner + "/requestBody" + media}, registry=registry, format_checker=formats,
                ).validate(request)

    return check
