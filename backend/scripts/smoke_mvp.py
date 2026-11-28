"""Run WW-08 through Nginx in a disposable, uniquely named Compose project."""

import argparse
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
REFERENCE = "2026-11-27T12:00:00Z"
FORECAST = {
    "initial_observation": {
        "kind": "catalog_observation", "source_id": "source_demo_01", "observation_id": "observation_demo_01",
    },
    "forecast_reference_time": REFERENCE, "forecast_horizon_s": 3600, "forecast_step_s": 900,
}
CAMF_PROFILE = {"specification_version": "1.2", "demonstration_only": True, "reference_time": REFERENCE}
ALERT = {
    "hazard_type": "wildfire", "recommended_action": "evacuate", "onset_time": "2026-11-27T12:15:00Z", "duration_s": 1800,
    "area": {"center": {"type": "Point", "coordinates": [24.018, 49.026]}, "semi_major_axis_m": 1000,
             "semi_minor_axis_m": 750, "azimuth_deg": 0},
}
ROLES_1_0 = {"observations", "hazard_forecast", "road_clock", "evacuation_points"}
MUTATE_FIXTURE = """
import re
import sys
from pathlib import Path

forecast_id, operation = sys.argv[1:]
assert re.fullmatch(r"forecast_[0-9a-f]{32}", forecast_id)
assert operation in ("corrupt", "remove")
path = Path("/var/lib/which-way/artifacts/forecasts") / forecast_id / "road_clock.geojson"
assert path.is_file() and not path.is_symlink()
if operation == "corrupt":
    path.write_bytes(b'{"intentionally_corrupted_ww08_fixture":true}')
else:
    path.unlink()
"""


def run(frontend_port: int, backend_port: int) -> dict:
    environment = {**os.environ, "FRONTEND_PORT": str(frontend_port), "BACKEND_PORT": str(backend_port), "WW08_PREVIEW": "0"}
    output: dict = {"scenario_id": "scenario_demo_01", "provenance": "synthetic"}

    def http(path: str, payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            f"http://127.0.0.1:{frontend_port}" + path, data, {"Content-Type": "application/json"},
        )
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            media = response.headers.get_content_type()
            return response.status, response.headers, json.loads(body) if media in {"application/json", "application/geo+json"} else body

    def expect(path, status=200, payload=None):
        received, headers, body = http(path, payload)
        assert received == status, (path, received, body)
        return headers, body

    def incident():
        return expect("/api/incidents", 201, {"scenario_id": "scenario_demo_01"})[1]["incident_id"]

    def forecast(incident_id):
        _, accepted = expect(f"/api/incidents/{incident_id}/forecasts", 202, FORECAST)
        identifier = accepted["forecast_id"]
        limit = monotonic() + 30
        while True:
            _, row = expect(f"/api/forecasts/{identifier}")
            if row["status"] == "completed":
                return row
            assert row["status"] in {"pending", "running"} and monotonic() < limit, row
            sleep(.15)

    def bundle(job):
        _, manifest = expect(job["manifest_url"])
        assert manifest["forecast_id"] == job["forecast_id"] and manifest["scenario_type"] == "synthetic"
        layers = {layer["role"]: expect(layer["url"])[1] for layer in manifest["layers"]}
        assert all(collection["forecast_id"] == job["forecast_id"] for collection in layers.values())
        return manifest, layers

    def route_input(incident_id, job, **settings):
        return {
            "incident_id": incident_id, "forecast_id": job["forecast_id"],
            "origin": {"type": "Point", "coordinates": [24.006, 49.01]},
            "departure_time": REFERENCE, "travel_mode": "driving", **settings,
        }

    with TemporaryDirectory(prefix="which-way-ww08-") as directory:
        override = Path(directory) / "compose.smoke.yaml"
        override.write_text(
            'services:\n  backend:\n    environment:\n      WHICH_WAY_EVACUATION_PREVIEW: "${WW08_PREVIEW}"\n'
            '      WHICH_WAY_ROUTING_MARGIN_S: "60"\n', encoding="utf-8",
        )
        project = "which-way-ww08-" + uuid4().hex[:12]
        prefix = ["docker", "compose", "-p", project, "-f", str(ROOT / "compose.yaml"), "-f", str(override)]

        def docker(*args):
            subprocess.run([*prefix, *args], cwd=ROOT, env=environment, check=True)

        try:
            docker("up", "--build", "--detach", "--wait", "--wait-timeout", "90")
            assert expect("/api/health")[1] == {"status": "ok"}
            assert expect("/api/scenarios/scenario_demo_01")[1]["scenario_type"] == "synthetic"
            incident_id = incident()
            legacy_job = forecast(incident_id)
            legacy = bundle(legacy_job)
            assert legacy[0]["schema_version"] == "1.0" and set(legacy[1]) == ROLES_1_0
            endpoint = "/api/routes?include_explanation=true"
            _, legacy_route = expect(endpoint, payload=route_input(incident_id, legacy_job))
            assert legacy_route["status"] == "route_found" and "explanation" not in legacy_route
            output["manifest_1_0"] = {"roles": sorted(legacy[1]), "opt_in_disabled_by_default": True}

            environment["WW08_PREVIEW"] = "1"
            docker("up", "--no-build", "--detach", "--wait", "--wait-timeout", "90")
            preview_job = forecast(incident_id)
            assert preview_job["forecast_id"] != legacy_job["forecast_id"] and bundle(legacy_job) == legacy
            manifest, layers = bundle(preview_job)
            assert manifest["schema_version"] == "1.1" and set(layers) == ROLES_1_0 | {"evacuation_deadlines"}
            assert [len(layers[role]["features"]) for role in ("observations", "hazard_forecast", "road_clock")] == [1, 4, 3]
            latest = {
                feature["properties"]["node_id"]: feature["properties"]["latest_departure_time"]
                for feature in layers["evacuation_deadlines"]["features"]
            }
            assert latest == {
                "demo_node_1": "2026-11-27T12:35:10Z", "demo_node_2": "2026-11-27T12:35:55Z",
                "demo_node_3": "2026-11-27T12:37:21Z",
            }
            output["manifest_1_1"] = {"layer_feature_counts": {role: len(data["features"]) for role, data in layers.items()},
                                      "latest_departures_utc": latest}
            command = route_input(incident_id, preview_job)
            headers, standard = expect("/api/routes", payload=command)
            assert headers["Cache-Control"] == "no-store" and "explanation" not in standard
            assert standard["status"] == "route_found" and standard["duration_s"] == 132 and standard["distance_m"] == 1315
            headers, explanation = expect(endpoint, payload=command)
            assert headers["Cache-Control"] == "no-store"
            assert {key: value for key, value in explanation.items() if key != "explanation"} == standard
            comparisons = explanation["explanation"]["comparisons"]
            assert [(item["strategy"], item["outcome"]) for item in comparisons] == [
                ("fastest", "route_found"), ("static", "route_found"), ("adaptive", "route_found"),
            ]
            output["route"] = {key: standard[key] for key in ("distance_m", "duration_s", "minimum_time_margin_s")}
            output["route"]["comparison_outcomes"] = {item["strategy"]: item["outcome"] for item in comparisons}

            _, at_boundary = expect(endpoint, payload={**command, "departure_time": latest["demo_node_1"]})
            assert at_boundary["status"] == "route_found"
            _, after = expect(endpoint, payload={**command, "departure_time": "2026-11-27T12:35:11Z"})
            assert after["status"] == "no_route" and "geometry" not in after
            block = after["explanation"]["comparisons"][0]["first_blocking_constraint"]
            assert block["edge_id"] == "demo_edge_2_3" and block["code"] == "hazard_deadline"
            _, insufficient = expect("/api/routes", payload={**command, "departure_time": "2026-11-27T13:00:01Z"})
            assert insufficient["status"] == "insufficient_data" and "geometry" not in insufficient
            _, mismatch = expect("/api/routes", 409, {**command, "incident_id": incident()})
            assert mismatch["error"]["code"] == "forecast_incident_mismatch"
            negatives = {
                "after_deadline": {"http": 200, "status": after["status"], "blocker": block["code"]},
                "outside_horizon": {"http": 200, "status": insufficient["status"]},
                "incident_mismatch": {"http": 409, "code": mismatch["error"]["code"]},
            }

            _, encoded = expect("/api/alerts/encode", payload={**CAMF_PROFILE, "alert": ALERT})
            _, decoded = expect("/api/alerts/decode", payload={**CAMF_PROFILE, "encoded_message": encoded["encoded_message"]})
            assert encoded["validation"]["status"] == decoded["validation"]["status"] == "valid"
            assert decoded["demonstration_only"] and decoded["alert"]["duration_band"] == "under_6_hours"
            assert decoded["alert"]["onset_time"] == ALERT["onset_time"]
            _, invalid = expect("/api/alerts/decode", 422, {**CAMF_PROFILE, "encoded_message": "AA=="})
            assert invalid["error"]["code"] == "invalid_camf"
            negatives["invalid_camf"] = {"http": 422, "code": invalid["error"]["code"]}
            headers, shell = expect(f"/citizen?incident_id={incident_id}")
            assert headers.get_content_type() == "text/html" and b'<div id="app"></div>' in shell
            output["camf"] = {"encode_http": 200, "decode_http": 200, "decoded_duration_band": decoded["alert"]["duration_band"]}
            output["citizen"] = {"http": 200, "scope": "SPA entry only"}

            docker("restart", "backend")
            limit = monotonic() + 45
            while True:
                try:
                    status, _, health = http("/api/health")
                    if status == 200 and health == {"status": "ok"}:
                        break
                except (URLError, ConnectionError):
                    pass
                assert monotonic() < limit, "The backend did not recover within 45 seconds."
                sleep(.25)
            assert expect(f"/api/incidents/{incident_id}")[1]["forecast_id"] == preview_job["forecast_id"]
            assert expect(f"/api/forecasts/{preview_job['forecast_id']}")[1] == preview_job
            assert bundle(preview_job) == (manifest, layers) and bundle(legacy_job) == legacy
            assert expect(endpoint, payload=command)[1] == explanation
            output["restart"] = "same active forecast, both manifest versions, all artifacts and route comparison"

            for change in ("corrupt", "remove"):
                broken = forecast(incident_id)
                docker("exec", "-T", "backend", "python", "-c", MUTATE_FIXTURE, broken["forecast_id"], change)
                _, failed = expect(f"/api/forecasts/{broken['forecast_id']}")
                assert failed["status"] == "failed" and failed["error"]["code"] == "artifact_integrity_error"
                _, refused = expect("/api/routes", payload=route_input(incident_id, broken))
                assert refused["status"] == "insufficient_data" and "geometry" not in refused
                assert expect(f"/api/incidents/{incident_id}")[1]["forecast_id"] == preview_job["forecast_id"]
                negatives[change + "_artifact"] = {
                    "forecast_error": failed["error"]["code"], "route_status": refused["status"], "fallback_verified": True,
                }
            assert bundle(preview_job) == (manifest, layers) and bundle(legacy_job) == legacy
            output["negative_checks"] = negatives
            return output
        finally:
            docker("down", "--volumes")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend-port", type=int, default=18142)
    parser.add_argument("--backend-port", type=int, default=18141)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(run(args.frontend_port, args.backend_port), indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8", newline="\n")
    print(result, end="")


if __name__ == "__main__":
    main()
