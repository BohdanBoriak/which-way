from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from test_camf import UNKNOWN_DURATION, b64


ENCODE = "/api/alerts/encode"
DECODE = "/api/alerts/decode"
PROFILE = {"specification_version": "1.2", "demonstration_only": True}
REFERENCE = "2026-11-27T12:00:00Z"
ENCODE_COMMAND = {
    **PROFILE, "reference_time": REFERENCE,
    "alert": {
        "hazard_type": "wildfire", "recommended_action": "evacuate",
        "onset_time": "2026-11-27T12:15:00Z", "duration_s": 1800,
        "area": {
            "center": {"type": "Point", "coordinates": [24.018, 49.026]},
            "semi_major_axis_m": 1000, "semi_minor_axis_m": 750, "azimuth_deg": 0,
        },
    },
}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "private", artifacts=tmp_path / "public")) as test_client:
        yield test_client


def test_real_api_encode_decode_and_structured_demo_output(client, check_openapi):
    encoded = client.post(ENCODE, json=ENCODE_COMMAND)
    assert encoded.status_code == 200, encoded.json()
    check_openapi(client, encoded, ENCODE, "encodeAlert", request=ENCODE_COMMAND)
    text = encoded.json()
    assert text["validation"]["status"] == "valid"
    assert any("official warning" in warning for warning in text["validation"]["warnings"])
    assert text["encoded_message"] == "DeI2GWBAJsW5kRQYsAD+AA=="

    command = {**PROFILE, "reference_time": REFERENCE, "encoded_message": text["encoded_message"]}
    decoded = client.post(DECODE, json=command)
    assert decoded.status_code == 200, decoded.json()
    check_openapi(client, decoded, DECODE, "decodeAlert", request=command)
    result = decoded.json()
    assert result["specification_version"] == "1.2" and result["demonstration_only"] is True
    assert result["validation"]["status"] == "valid"
    assert result["alert"] == {
        "hazard_type": "wildfire", "recommended_action": "evacuate",
        "onset_time": "2026-11-27T12:15:00Z", "duration_band": "under_6_hours",
        "area": {
            "center": {"type": "Point", "coordinates": [24.018013, 49.025864]},
            "semi_major_axis_m": 1021, "semi_minor_axis_m": 755, "azimuth_deg": 0,
        },
    }


def test_decode_unknown_duration_independent_vector(client, check_openapi):
    command = {**PROFILE, "reference_time": "2023-12-31T23:59:00Z", "encoded_message": b64(UNKNOWN_DURATION)}
    response = client.post(DECODE, json=command)
    assert response.status_code == 200
    check_openapi(client, response, DECODE, "decodeAlert", request=command)
    assert response.json()["alert"]["duration_band"] == "unknown"
    assert response.json()["alert"]["onset_time"] == "2024-01-01T00:02:00Z"


@pytest.mark.parametrize(("path", "value", "code"), [
    (("specification_version",), "1.1", "invalid_request"),
    (("demonstration_only",), False, "invalid_request"),
    (("demonstration_only",), 1, "invalid_request"),
    (("reference_time",), "2026-11-27T12:00:00+00:00", "invalid_request"),
    (("alert", "hazard_type"), "storm", "invalid_request"),
    (("alert", "recommended_action"), "stay", "invalid_request"),
    (("alert", "onset_time"), "2026-11-27T12:15:01Z", "invalid_request"),
    (("alert", "onset_time"), "2026-11-27T12:15:00.000Z", "invalid_request"),
    (("alert", "onset_time"), "2026-12-07T00:00:00Z", "invalid_camf"),
    (("alert", "area", "center", "coordinates"), [180.001, 0], "invalid_request"),
    (("alert", "area", "center", "coordinates"), [24.0, -90.001], "invalid_request"),
    (("alert", "area", "center", "coordinates"), ["24.018", 49], "invalid_request"),
    (("alert", "area", "semi_major_axis_m"), 749, "invalid_camf"),
    (("alert", "area", "semi_minor_axis_m"), 26, "invalid_camf"),
    (("alert", "area", "azimuth_deg"), 90, "invalid_request"),
    (("alert", "duration_s"), 21600, "invalid_camf"),
    (("alert", "duration_s"), 43200, "invalid_camf"),
    (("alert", "duration_s"), 86400, "invalid_request"),
    (("alert", "duration_s"), "1800", "invalid_request"),
])
def test_encode_validation_is_canonical_422(client, check_openapi, path, value, code):
    command = deepcopy(ENCODE_COMMAND)
    field = command
    for key in path[:-1]:
        field = field[key]
    field[path[-1]] = value
    response = client.post(ENCODE, json=command)
    assert response.status_code == 422 and response.json()["error"]["code"] == code
    check_openapi(client, response, ENCODE, "encodeAlert")


@pytest.mark.parametrize("message", ["AA==", "*not/base64*", "DeI2GWBAJsW5kRQYsAD+AQ==", "TeI2GWBAJsW5kRQYsAD+AA=="])
def test_decode_validation_returns_contract_example_error(client, check_openapi, message):
    command = {**PROFILE, "reference_time": REFERENCE, "encoded_message": message}
    response = client.post(DECODE, json=command)
    assert response.status_code == 422
    assert response.json() == {"error": {
        "code": "invalid_camf", "message": "The demonstration message is not a supported CAMF payload.",
    }}
    check_openapi(client, response, DECODE, "decodeAlert", request=command)


def test_decode_refuses_non_demo_request_even_with_correct_payload(client, check_openapi):
    command = {**PROFILE, "demonstration_only": False, "reference_time": REFERENCE,
               "encoded_message": "DeI2GWBAJsW5kRQYsAD+AA=="}
    response = client.post(DECODE, json=command)
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_request"
    check_openapi(client, response, DECODE, "decodeAlert")
