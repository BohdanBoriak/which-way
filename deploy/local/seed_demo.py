"""Create the synthetic training incident on a fresh local stack so GET /api/demo returns "available".

Idempotent: exits without changes when the demo is already available. Uses only the standard library, so it runs in the
backend image. Usage: python seed_demo.py [base_url]   (default http://backend:8000)
"""

import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://backend:8000").rstrip("/")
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


def main() -> int:
    wait_healthy()
    status, demo = call("GET", "/api/demo")
    if status == 200 and demo.get("status") == "available":
        print(f"demo already available: incident={demo['incident_id']} forecast={demo['forecast_id']}")
        return 0

    status, incident = call("POST", "/api/incidents", {"scenario_id": "scenario_demo_01"})
    if status != 201:
        raise SystemExit(f"createIncident failed: {status} {incident}")
    print(f"incident: {incident['incident_id']}")

    status, accepted = call("POST", f"/api/incidents/{incident['incident_id']}/forecasts", FORECAST)
    if status != 202:
        raise SystemExit(f"startForecast failed: {status} {accepted}")
    print(f"forecast: {accepted['forecast_id']} accepted")

    deadline = time.monotonic() + 600
    while True:
        _, forecast = call("GET", f"/api/forecasts/{accepted['forecast_id']}")
        if forecast.get("status") not in ("pending", "running") or time.monotonic() > deadline:
            break
        time.sleep(2)
    if forecast.get("status") != "completed":
        raise SystemExit(f"forecast did not complete: {forecast}")

    status, demo = call("GET", "/api/demo")
    print(f"demo: {demo.get('status')} incident={demo.get('incident_id')} forecast={demo.get('forecast_id')}")
    return 0 if demo.get("status") == "available" else 1


if __name__ == "__main__":
    sys.exit(main())
