# Architecture

The monorepo runs two application containers in Docker Compose. The Python 3.12 and FastAPI backend is a modular monolith. Nginx serves one Vue 3, TypeScript, and Vite application, with MapLibre GL JS for maps. The [product concept](PRODUCT_CONCEPT.md) focuses on forecasting evacuation access and communicating the next action.

REST is the control plane for commands, application state, and personalized operations. Nginx routes same-origin `/api/` requests to `backend:8000` on the Compose network. It serves the UI and public artifacts. FastAPI owns request validation, application errors, and application access checks. SQLite stores application state in private backend storage. The development ports bind to loopback. External deployment requires server-side operator authorization. The SPA route `/operator` is a navigation path.

## Backend responsibilities

| Component | Responsibility |
| --- | --- |
| Geodata & Scenarios | Prepare, validate, and load scenario data. Keep `HazardInputs`, `Observation`, `Wind`, `RoadNetwork`, `RoadNode`, `RoadEdge`, `SpatialLayer`, and `SourceMetadata` as the existing inputs. |
| Incidents | Store incident state and its current published forecast version. |
| Pipeline Orchestrator | In WW-01.1B, persist job state, dispatch engines in order, handle errors and restarts, and publish validated results atomically. |
| Detection Engine | Derive an initial spatial hazard state from prepared satellite observations. MVP consumes interpreted products. |
| Forecast Engine | Produce the hazard arrival field using an isotropic control model and an anisotropic main model. More complex physics and ensembles are future extensions. |
| Planner Engine | Generate Road Clock, evacuation deadlines, and network analytics. Independently answer personalized adaptive routing requests, validate the full route, and return structured comparisons. Critical-road and resilience analytics follow core routing. Stress testing is optional. |
| Alerts | Demonstrate encoding and decoding with Galileo EWSS CAMF Issue 1.2 and a separate browser handoff. All demonstration warnings stay local. |
| SOS | Optional demonstration exchanges in private storage. Operator access requires server-side authorization. |

The orchestrator calls Detection, Forecast, and forecast-wide Planner analysis once per forecast. A personalized route request pins a published `forecast_id` and uses prepared network results for that version. It never starts a new wildfire forecast. Engine boundaries use typed Python calls. Mathematical code has no dependency on FastAPI, SQLite, the orchestrator, HTTP, Vue, or MapLibre. See the [mathematical requirements](MATHEMATICAL_REQUIREMENTS.md).

## Frontend responsibilities

The operator workflow is map-first. The citizen workflow is action-first, with optional map context. The planned TypeScript Action Engine takes structured backend results and produces a deterministic next-action view. It runs independently of map loading and uses local UI state transitions. Route admissibility and freshness evidence come from the backend and the selected forecast. The citizen frontend renders approved text and Calm Mode presentation locally. See the [design and frontend handoff](FRONTEND_HANDOFF.md).

## Storage and forecast publication

| Compose volume | Backend mount | Frontend server mount |
| --- | --- | --- |
| `public_artifacts` | `/var/lib/which-way/artifacts`, read/write | `/srv/which-way/artifacts`, read-only |
| `private_storage` | `/var/lib/which-way/private`, read/write | No mount |

The backend is the sole writer of public artifacts. Each forecast gets a unique `forecast_id` and an immutable directory at `forecasts/{forecast_id}/`. Stage on the same volume under `.staging/`. Validate the complete bundle, then atomically rename the ready directory or publish the manifest last with an atomic rename. Nginx serves approved file names only from forecast directories with a manifest. Reject links and keep staging paths separate from the public namespace.

Once every file is visible, persist `completed` and the current forecast pointer. A restarted orchestrator reconciles durable job state with publication state. A pending or failed replacement leaves the last completed forecast active. Use an idempotent retry or mark the job failed when recovery cannot prove that the output is complete.

SQLite, raw data, secrets, internal working files, and personalized route and SOS data belong in private backend storage or private API flows. The frontend server sees only the read-only public volume.

Run Uvicorn directly for backend development, use Vite's local proxy for frontend development, or run the two-service Compose stack. See [Development](DEVELOPMENT.md).
