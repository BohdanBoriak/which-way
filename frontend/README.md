# WHICH WAY frontend

One shared Vue 3, TypeScript, and Vite application serves both user interfaces:

| Route | Interface | Directory |
| --- | --- | --- |
| `/operator` | Operator Dashboard | `src/operator/` |
| `/citizen` | Citizen Interface | `src/citizen/` |

`/` and unknown paths redirect to `/operator`.

## Structure

```text
src/
  api/        Centralized backend client. All requests use same-origin /api/ URLs.
  assets/     Global styles and shared design tokens (main.css).
  citizen/    Citizen Interface views and components.
  map/        Shared MapLibre map component and map defaults.
  operator/   Operator Dashboard views and components.
  router/     Application routes.
  shared/     Components used by both interfaces.
```

Rules for parallel work:

- Keep interface-specific code in `src/operator/` or `src/citizen/`.
- Move a component to `src/shared/` only when both interfaces use it, and coordinate changes to `src/shared/`, `src/map/`, `src/api/`, `src/router/`, and `src/assets/main.css`.
- Add backend calls only in `src/api/`, with types taken from the agreed OpenAPI contract in `contracts/`. `GET /api/health` is currently the only confirmed endpoint.
- Add map layers through the `ready` event of `MapView.vue`, which provides the MapLibre `Map` instance. Do not create a second map wrapper.
- Label any local demonstration data explicitly. Never fall back silently to fabricated data.

## Development

Requires Node.js 22 or later. From `frontend/`:

```powershell
npm ci
npm run dev
```

Vite serves the application at `http://localhost:5173` and proxies `/api/` to `http://127.0.0.1:8000`, preserving the path. If the backend uses another port, set `WHICH_WAY_API_TARGET` before starting Vite:

```powershell
$env:WHICH_WAY_API_TARGET = 'http://127.0.0.1:8001'; npm run dev
```

Checks:

```powershell
npm run typecheck
npm test
npm run build
```

## Container

`Dockerfile` builds the application and serves it with Nginx on port 80. `nginx.conf` provides SPA routing, proxies `/api/` to `http://backend:8000`, and serves the read-only `public_artifacts` volume mounted at `/srv/which-way/artifacts` under `/data/`. Directory listings, hidden paths, and `.tmp`, `.part`, and `.partial` files are not served.

The basemap is loaded from the keyless public OpenFreeMap service, so the map needs internet access.
