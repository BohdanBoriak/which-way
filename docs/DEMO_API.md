# Demonstration API

`GET /api/demo` tells the public demonstration interface which training incident to open. Contract: `getDemo` in [openapi.yaml](../contracts/openapi.yaml). Implementation: `backend/app/demo.py`.

## Purpose

The demonstration screens need a training incident with a finished forecast. Instead of baking an incident ID into the frontend build, the frontend asks the backend at runtime. The endpoint only reads existing state: a public GET never creates incidents or starts forecasts.

Only incidents of `synthetic` (training) scenarios qualify. Current and historical scenarios are never returned. Training data must never be presented as live hazard information, so the frontend always shows its training labels.

## Response

HTTP 200 in every case, with `Cache-Control: no-store`. Every field is present.

- `available`: `reason` is `null`; `scenario_id`, `incident_id`, `forecast_id` and `manifest_url` are set. `route_data_available` is `true` when the forecast has stored road-clock data for route calculation.
- `unavailable`: `reason` is set; identifiers and `manifest_url` are `null`; `route_data_available` is `false`.
- `demonstration_only` is always `true`.

## Selection rules

1. If `WHICH_WAY_DEMO_INCIDENT_ID` is set, that incident is used (`selection: configured`). It must exist, belong to a synthetic scenario and have a forecast that completed and passed artifact integrity checks. There is no fallback to auto-discovery when the pinned incident is unusable.
2. Otherwise (`selection: latest_completed`), the backend takes the newest active synthetic incident whose current forecast completed and passed artifact integrity checks.

A forecast whose published files fail the integrity check counts as not completed.

## Reasons

| Reason | Selection | Meaning |
| --- | --- | --- |
| `not_configured` | `latest_completed` | No variable set and no active synthetic incident has a completed forecast. |
| `configured_id_invalid` | `configured` | The variable is not a valid identifier. |
| `configured_incident_not_found` | `configured` | The pinned incident does not exist. |
| `configured_incident_not_synthetic` | `configured` | The pinned incident belongs to a non-synthetic scenario. |
| `forecast_not_completed` | `configured` | The pinned incident has no completed, integrity-checked forecast. |

## Configuration

`WHICH_WAY_DEMO_INCIDENT_ID` is optional and read once at backend start. No deployment change is needed: auto-discovery works without it. Pinning an incident would require the administrator to add the variable to the compose or environment configuration and restart the backend; that is out of scope for this change.

## Making the demonstration available in production

1. Open the Operator Dashboard and create an incident for `scenario_demo_01`.
2. Start a forecast for that incident and wait until it completes.
3. `GET /api/demo` now returns `available` with that incident, and the demonstration interface opens it automatically.

## Limitations

- Any operator-created synthetic incident can be chosen; the newest one with a completed forecast wins. A newer test incident replaces the previous demonstration.
- Without a completed forecast the endpoint stays `unavailable`; starting a forecast is an operator action.
- The response describes training data only and is not hazard information.
