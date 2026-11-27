# Architecture

The monorepo targets two application containers managed by Docker Compose. The Python 3.12 and FastAPI backend is a modular monolith. The Nginx frontend container will serve the Vue 3, TypeScript, and Vite application, which uses MapLibre GL JS for maps. The current Compose file starts the backend.

REST is the control plane for commands, application state, and personalized operations. Nginx and FastAPI share gateway functions. Nginx owns same-origin request forwarding and static serving. FastAPI owns API validation, application errors, and application access checks. The backend uses Python calls and typed data structures between modules. SQLite stores application state in private backend storage.

WW-01 prepares the scenario catalog, incident state, and typed geospatial inputs. WW-01.1 will add a Pipeline Orchestrator as an internal Python module. The mathematical engines consume prepared data and remain independent of the API, SQLite, and the orchestrator.

## Storage and forecast publication

| Compose volume | Backend mount | Frontend server mount |
| --- | --- | --- |
| `public_artifacts` | `/var/lib/which-way/artifacts`, read/write | `/srv/which-way/artifacts`, read-only |
| `private_storage` | `/var/lib/which-way/private`, read/write | No mount |

The backend is the sole writer of public artifacts. Each forecast gets a unique `forecast_id` and an immutable publication directory. Stage each public file on the same filesystem as its destination, then publish it with an atomic rename. Publish the manifest last, also atomically, once every file it references is ready. The manifest makes a complete forecast discoverable and records or points to source and forecast metadata.

The frontend server will expose committed public artifacts at same-origin `/data/` URLs. Temporary staging paths must be excluded from HTTP serving. SQLite files, secrets, raw personal data, and other internal working files stay in private storage.

## Planned backend modules

| Module | Responsibility |
| --- | --- |
| `geodata` | Ingest and prepare geospatial observations and reference data with provenance. |
| `scenarios` | List scenario metadata and provide validated inputs to scientific engines. |
| `hazard` | Compute wildfire propagation and publish forecast artifacts. |
| `road_clock` | Determine road segment availability over time. |
| `routing` | Compute time-dependent evacuation routes or report no route. |
| `alerts` | Encode and decode demonstration emergency warnings. |
| `incidents` | Manage incident and forecast state. |
| `sos` | Manage demonstration SOS events. |

Run Uvicorn directly for local backend development or use Compose for deployment checks. During frontend development, Vite will proxy browser requests to the local backend. See [Development](DEVELOPMENT.md) for ports, paths, and commands.
