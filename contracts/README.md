# Public API handoff

The next iteration will establish the agreed OpenAPI specification here as the canonical public API contract. The only application endpoint in this foundation is `GET /api/health`, which returns HTTP 200 and `{"status":"ok"}`. FastAPI exposes its generated schema at `/openapi.json`.

## Conventions for the next contract

- Exchange JSON payloads as `application/json`. Use WGS84 longitude, latitude order for GeoJSON positions.
- Represent absolute timestamps in UTC using ISO 8601 with a `Z` suffix. Use metric units and document each quantity's unit in the contract.
- Use a unique `forecast_id` for each forecast version. Give published artifacts immutable URLs associated with that version.
- Return public artifact URLs under `/data/`. Frontend code should load them over HTTP and use the manifest to identify the forecast and its data sources.
- Define explicit outcomes for errors, unavailable or insufficient data, and no route. The next contract will specify their status codes and payload shapes.

## Frontend development

Configure Vite's development server to proxy `/api/` to `http://127.0.0.1:8000`, preserving the path and using the configured backend port if it differs. Use relative API URLs in the browser. When HTTP artifact serving is available, proxy `/data/` to the service that serves the public artifacts, preserving the path. See the [deployment plan](../docs/DEVELOPMENT.md#frontend-integration).
