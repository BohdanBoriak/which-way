# WHICH WAY frontend

The public Citizen location screen is available at `/` and `/citizen`. Incident links remain at
`/citizen?incident_id=…`. Operator sign-in navigates directly to `/operator` so the release proxy can
enforce authentication.

The location screen uses browser geolocation over HTTPS (or trusted localhost) and supports manual map
selection. It keeps coordinates in memory and sends each selected position to
`POST /api/location/assessment`. Nearby NASA FIRMS thermal anomalies appear as separate map markers
with source and acquisition details. Unconfirmed coverage can leave hazards undetected.

The live `/demo` page discovers a **synthetic** incident through `GET /api/demo` at runtime.
`/demo?incident_id=…` opens the specified training incident directly. Both use the backend's published
forecast. With `route_data_available: false`, the discovered exercise omits route controls.
If no exercise is available, the page directs the visitor to an operator-provided demonstration link.

## Run the synthetic demonstration

Use Node.js 22.22.2, 24.15.0, or a compatible newer release. Run from `frontend/`:

```powershell
npm ci
npm run dev:mock
```

1. Open `/operator`, create an incident and run the forecast with the default catalog observation and timing.
2. Wait for publication. Move the forecast slider to update the hazard geometry and Road Clock. Select the synthetic ignition and run again to demonstrate a failed replacement while preserving the published forecast.
3. Open the Citizen Interface from the incident link, or use **Preview simulated alert** to begin from the mock-only alert page. Acknowledge the simulation and follow the same Citizen flow. Use the fixture start and request a driving route. On the scenario clock, departures at 12:05, 12:15 and 12:35 UTC replay the contract's route found, no route and insufficient data cases, respectively.
4. Open the Galileo EWSS form to exercise the encode request and the invalid decode example. A validated encoded payload requires the backend.

Mock mode uses the canonical HTTP and GeoJSON fixtures directly. Its single demo incident lives in the Vite process and is reset when the server restarts. Its basemap is intentionally blank so the demo can run offline after installing packages.

## Connect to the backend

`npm run dev` uses the live API. Vite proxies `/api/` and `/data/` to `http://127.0.0.1:8000` by default. Set `WHICH_WAY_API_TARGET` and `WHICH_WAY_DATA_TARGET` before starting Vite when those services use other origins. In Operator Dashboard, select `scenario_demo_01`, create an incident, and run a forecast. The operator polls the accepted forecast ID. The backend can report `engine_unavailable` until the Planner is deployed. Open the incident's Citizen Interface link to inspect its current state. Explicit mock mode demonstrates the completed forecast, routes and Galileo controls with fixtures. The OpenFreeMap basemap requires network access. If it fails to load, the scenario boundary remains visible over a plain background.

```powershell
npm run typecheck
npm test
npm run build
```

API types follow `contracts/openapi.yaml`. Published artifacts are parsed against the canonical JSON schemas and checked for matching identifiers and forecast times before display. Both screens use the same API client and MapLibre layers. Screen layouts and global styles are separate from the request and selection logic.

The Citizen Action Engine is a pure transition module under `src/citizen/action/`. It withdraws guidance if incident or forecast revalidation fails, the forecast changes, connectivity is lost, the forecast window ends, or inputs change. For a current scenario, every route check asks for a fresh browser position and uses the time the request is sent. Playback inputs are under **Demo and advanced route options**. The Citizen map uses the latest published hazard frame at or before the requested departure and evaluates the Road Clock display at the exact departure offset. The route result must pass runtime validation and match the pinned forecast. Model provenance, forecast creation time, and last confirmation are displayed separately. The mock alert is labeled and delivers no system notification. Turn-by-turn maneuvers, voice, sharing and offline navigation require separate integration.

## Container

The frontend image uses the same `frontend/` build context as the Compose service:

```powershell
docker build -t which-way-frontend ./frontend
```

Nginx serves port 80, resolves `backend:8000` on the Docker network and preserves same-origin API paths. Compose mounts `public_artifacts` read-only at `/srv/which-way/artifacts`. Nginx serves allowable artifact files in committed forecast directories and supports direct browser navigation to the SPA routes. The image uses live mode. Manifest 1.0 validation bundles local schema copies from `src/map/schemas/`, checked against the canonical files by tests. Update those copies when changing the supported schema. Mock HTTP fixtures and the proposed 1.1 analytics remain outside the production bundle.
