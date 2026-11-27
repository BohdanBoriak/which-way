# WHICH WAY frontend

The shared Vue application serves the Operator Dashboard at `/operator` and the Citizen Interface at `/citizen?incident_id=…`.

## Run the synthetic demonstration

Use Node.js 22.22.2, 24.15.0, or a compatible newer release. Run from `frontend/`:

```powershell
npm ci
npm run dev:mock
```

1. Open `/operator`, create an incident and run the forecast with the default catalog observation and timing.
2. Wait for publication. Move the forecast slider to update the hazard geometry and Road Clock. Select the synthetic ignition and run again to demonstrate a failed replacement while preserving the published forecast.
3. Open the Citizen Interface from the incident link. Use the fixture start and request a driving route. On the scenario clock, departures at 12:05, 12:15 and 12:35 UTC replay the contract's route found, no route and insufficient data cases, respectively.
4. Open the Galileo EWSS form to exercise the encode request and the invalid decode example. A validated encoded payload requires the backend.

Mock mode uses the canonical HTTP and GeoJSON fixtures directly. Its single demo incident lives in the Vite process and is reset when the server restarts. Its basemap is intentionally blank so the demo can run offline after installing packages.

## Connect to the backend

`npm run dev` uses the live API. Vite proxies `/api/` and `/data/` to `http://127.0.0.1:8000` by default. Set `WHICH_WAY_API_TARGET` and `WHICH_WAY_DATA_TARGET` before starting Vite when those services use other origins. WW-01 serves health, the scenario catalog, and incident creation and retrieval. In Operator Dashboard, select `scenario_demo_01`, create an incident, then open its Citizen Interface link. The citizen view shows the demonstration starting positions and the unpublished forecast state. Use explicit mock mode for the forecast and Galileo demonstrations. The OpenFreeMap basemap requires network access. If it fails to load, the scenario boundary remains visible over a plain background.

```powershell
npm run typecheck
npm test
npm run build
```

API types follow `contracts/openapi.yaml`. Published artifacts are parsed against the canonical JSON schemas and checked for matching identifiers and forecast times before display. Both screens use the same API client and MapLibre layers. Screen layouts and global styles are separate from the request and selection logic.

## Container

Build from the repository root so the image build can read the canonical schemas:

```powershell
docker build -f frontend/Dockerfile -t which-way-frontend .
```

Nginx serves port 80, resolves `backend:8000` on the Docker network and preserves same-origin API paths. Mount `public_artifacts` read-only at `/srv/which-way/artifacts`. Nginx serves the contract's manifest and GeoJSON paths under `/data/forecasts/` and supports direct browser navigation to the SPA routes. The compiled production image uses live mode.
