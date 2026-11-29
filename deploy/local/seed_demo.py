"""Create the synthetic training incident on a fresh local stack so GET /api/demo returns "available".

After the synthetic demo it also creates an active incident for the bundled historical replay scenario_emsr435
(Copernicus EMSR435, Chornobyl 2020) with a completed forecast, when the backend lists that scenario.

Idempotent: exits without changes when the demo is already available (the historical incident is seeded together with
it on the first run). Uses only the standard library, so it runs in the backend image.
Usage: python seed_demo.py [base_url] [--historical]   (default http://backend:8000; --historical seeds only EMSR435)
"""

import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ARGS = [item for item in sys.argv[1:] if not item.startswith("--")]
HISTORICAL_ONLY = "--historical" in sys.argv[1:]
BASE = (ARGS[0] if ARGS else "http://backend:8000").rstrip("/")
HISTORICAL_ID = "scenario_emsr435"
FORECAST = {
    "initial_observation": {
        "kind": "catalog_observation", "source_id": "source_demo_01", "observation_id": "observation_demo_01",
    },
    "forecast_reference_time": "2026-11-27T12:00:00Z",
    "forecast_horizon_s": 3600,
    "forecast_step_s": 900,
}


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    request = Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def wait_healthy(timeout_s: float = 120) -> None:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            if call("GET", "/api/health") == (200, {"status": "ok"}):
                return
        except (URLError, OSError):
            pass
        if time.monotonic() > deadline:
            raise SystemExit("Backend did not become healthy.")
        time.sleep(2)


def run_forecast(scenario_id: str, command: dict) -> tuple[str, str]:
    status, incident = call("POST", "/api/incidents", {"scenario_id": scenario_id})
    if status != 201:
        raise SystemExit(f"createIncident failed for {scenario_id}: {status} {incident}")
    print(f"incident: {incident['incident_id']} ({scenario_id})")

    status, accepted = call("POST", f"/api/incidents/{incident['incident_id']}/forecasts", command)
    if status != 202:
        raise SystemExit(f"startForecast failed for {scenario_id}: {status} {accepted}")
    print(f"forecast: {accepted['forecast_id']} accepted")

    deadline = time.monotonic() + 600
    while True:
        _, forecast = call("GET", f"/api/forecasts/{accepted['forecast_id']}")
        if forecast.get("status") not in ("pending", "running") or time.monotonic() > deadline:
            break
        time.sleep(2)
    if forecast.get("status") != "completed":
        raise SystemExit(f"forecast did not complete for {scenario_id}: {forecast}")
    return incident["incident_id"], accepted["forecast_id"]


def seed_historical() -> int:
    status, scenario = call("GET", f"/api/scenarios/{HISTORICAL_ID}")
    if status != 200:
        print(f"historical scenario {HISTORICAL_ID} is not listed; skipped")
        return 0
    observation = next(
        (item for item in scenario["initial_observations"] if item["observation_id"].startswith("emsr435_flame")), None,
    )
    if observation is None:
        print(f"historical scenario {HISTORICAL_ID} has no active-flame observation; skipped")
        return 1
    incident_id, forecast_id = run_forecast(HISTORICAL_ID, {
        "initial_observation": {
            "kind": "catalog_observation", "source_id": observation["source_id"],
            "observation_id": observation["observation_id"],
        },
        "forecast_reference_time": scenario["reference_time"],
        "forecast_horizon_s": 21600,
        "forecast_step_s": 1800,
    })
    print(f"historical: incident={incident_id} forecast={forecast_id} completed")
    print("")
    print(f"EMSR435 incident ID: {incident_id}")
    print(f"  Operator: /operator -> Situations -> 'Open incident by ID' -> {incident_id}")
    print(f"  Citizen:  /citizen?incident_id={incident_id}")
    return 0


def main() -> int:
    wait_healthy()
    if HISTORICAL_ONLY:
        return seed_historical()
    status, demo = call("GET", "/api/demo")
    if status == 200 and demo.get("status") == "available":
        print(f"demo already available: incident={demo['incident_id']} forecast={demo['forecast_id']}")
        return 0

    run_forecast("scenario_demo_01", FORECAST)
    status, demo = call("GET", "/api/demo")
    print(f"demo: {demo.get('status')} incident={demo.get('incident_id')} forecast={demo.get('forecast_id')}")
    print(f"Training incident ID: {demo.get('incident_id')}  (Citizen: /citizen?incident_id={demo.get('incident_id')})")
    if demo.get("status") != "available":
        return 1
    return seed_historical()


if __name__ == "__main__":
    sys.exit(main())
