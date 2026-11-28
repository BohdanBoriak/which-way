# Public API and artifacts

[OpenAPI 3.1](openapi.yaml) is the canonical MVP REST contract. The WW-01 backend implements `GET /api/health`, `GET /api/scenarios`, `GET /api/scenarios/{scenario_id}`, `POST /api/incidents`, and `GET /api/incidents/{incident_id}`. FastAPI exposes the implemented operations at `/openapi.json`.

- [Manifest 1.0](schemas/forecast-manifest.schema.json) and the [original GeoJSON schema](schemas/geojson.schema.json) define the default artifact format. [Version 1.1 artifact schemas and REST proposals](WW-01.1A_PROPOSAL.md) describe optional deadline and analytics outputs.
- [HTTP fixtures](examples/api.json) and the [example forecast manifest](examples/forecasts/forecast_demo_01/manifest.json) provide synthetic test data.
- The [frontend handoff](../docs/FRONTEND_HANDOFF.md) defines request sequences and the rules spanning API responses and files.

From the repository root, create a Python 3.12 tooling environment and install the pinned checker dependencies.

```sh
python3.12 -m venv .venv/contracts
.venv/contracts/bin/python -m pip install -r contracts/requirements.lock
.venv/contracts/bin/python contracts/check_contracts.py
```

On Windows, create the environment with `py -3.12 -m venv .venv\contracts` and run the same install and checker commands with `.\.venv\contracts\Scripts\python.exe`. The checker validates OpenAPI, JSON schemas and HTTP and artifact fixtures, including the [synthetic 1.1 bundle](examples/forecasts/forecast_analysis_demo_01/manifest.json). The development lock includes direct and transitive dependencies. The production backend image installs only backend runtime dependencies.

## Conventions

- Use `application/json` for REST and the manifest, and `application/geo+json` for standalone map layers. Positions are two-dimensional WGS84 `[longitude, latitude]`. Bounds are `[west, south, east, north]` and cover a region that does not cross the antimeridian. Publish closed polygon rings with RFC 7946 winding. [GeoJSON RFC 7946](https://www.rfc-editor.org/rfc/rfc7946)
- Send absolute timestamps as RFC 3339 UTC values with a `Z` suffix. Use meters for distance, seconds for elapsed time, meters per second for speed, and degrees for direction. `wind_from_deg` describes where the wind comes from, clockwise from north.
- Treat IDs as opaque. A calculation gets a new `forecast_id`. Keep that ID across status, manifest, layers, and route results. Use root-relative same-origin URLs.
- API errors return `{"error":{"code":"…","message":"…"}}` with an appropriate HTTP status. Route evaluation returns HTTP 200 for `route_found`, `no_route`, or `insufficient_data`. A failed forecast job is a status response with its own `error`.

## Frontend development

Proxy `/api/` to `http://127.0.0.1:8000` for live operations, preserving paths. Use a development mock for planned operations and serve mock artifacts under the same-origin `/data/` path. Keep mock mode explicit. See the [integration instructions](../docs/FRONTEND_HANDOFF.md#local-integration).

The live catalog includes `scenario_demo_01` with synthetic provenance. A newly created incident returns HTTP 201 and persists with `status: created` and `forecast_id: null`. Forecasts, routes, alerts, SOS, and public artifact publishing remain planned. [Geospatial inputs and preparation commands](../docs/GEODATA.md)

## Location assessment

`POST /api/location/assessment` (`assessLocation`, tag `Location`) assesses one position and always returns HTTP 200 with `Cache-Control: no-store`, except HTTP 422 with the error envelope for invalid input or a position time more than 5 minutes in the future. Every response field is present; absent values are `null` or empty arrays. Technical failures return `unavailable` with reason `assessment_failed`. Missing, stale or failed data never becomes `no_known_hazards`. The FIRMS adapter never returns `no_known_hazards`: with no valid recent hotspot in range it returns `insufficient_coverage` / `coverage_unverified`, keeping `observation_data` and `observation_count: 0`, so the screen can say that no hotspots were found in the available data while coverage is unconfirmed. The search radius only bounds the observation search; it is not a hazard zone or a safe distance. A thermal anomaly is not a confirmed wildfire. `incident_id`, `forecast_id` and `first_hazard_at` are set only for `active_hazard`, which only a published, unexpired forecast of an active incident from a `current` scenario can produce. The server neither stores nor logs positions. Sources, freshness rules and limitations: [location assessment](../docs/LOCATION_ASSESSMENT.md).

Frontend integration for `frontend/src/citizen/locationAssessment.ts`:

- Build the request from `LocationSelection`: `position: { type: 'Point', coordinates }` in `[longitude, latitude]` order, `source` unchanged, `accuracy_m: accuracy ?? null`, and `observed_at: new Date(timestamp).toISOString()` (UTC with `Z`). Staleness (missing `observed_at` or older than 15 minutes) and accuracy (missing or above 5000 m) checks apply only to `geolocation`.
- Keep the snake_case `status` values of the current TypeScript union and add `'nearby_observations'`. Map `incident_id` to `incidentId` for `active_hazard`. Carry `reason`, `observations`, `observation_count`, `search_radius_m` and `observation_data.attribution` where the screen shows them.
- Treat an HTTP error, a network failure or an unknown status as `unavailable`. Never infer `no_known_hazards` on the client.

## Demonstration discovery

`GET /api/demo` (`getDemo`, tag `Demonstration`) reports which training incident the demonstration interface should open. It always returns HTTP 200 with `Cache-Control: no-store`; every field is present and absent values are `null`. Only incidents of `synthetic` scenarios qualify, and the request never creates incidents or starts forecasts. `selection: configured` means the incident is pinned by the server variable `WHICH_WAY_DEMO_INCIDENT_ID`; `latest_completed` means the newest active synthetic incident whose forecast completed and passed artifact integrity checks. `unavailable` carries a `reason` and null identifiers. Training data must never be presented as live hazard information. Selection rules and operator steps: [demonstration API](../docs/DEMO_API.md).

Frontend integration for `frontend/src/citizen/demoIncident.ts`:

- `resolveConfiguredDemo()` (which in open PR #18 returns `VITE_DEMO_INCIDENT_ID`) should call `GET /api/demo` and use `incident_id` when `status` is `available`. A build-time variable is then unnecessary.
- Keep the `/demo?incident_id=` override; it takes precedence over discovery.
- Treat an HTTP error, a network failure, an unknown status or `unavailable` as no demonstration available.
- Always show the training labels on demonstration screens, whichever way the incident was found.
