# Forecast orchestration

WHICH WAY is an experimental decision-support prototype. The WW-01.1B pipeline manages forecast inputs, execution, publication, and recovery. The working deployment uses the existing FastAPI and Nginx containers. Nginx proxies the API and reads published artifacts from its read-only volume. FastAPI alone writes forecast jobs and artifacts.

## Frontend handoff

| Endpoint | Live behavior |
| --- | --- |
| POST /api/incidents/{incident_id}/forecasts | **202** returns forecast_id and pending status after saving the job. **404** indicates an unknown incident or unavailable scenario. **409** indicates a pending or running job for that incident. **422** indicates an invalid request or unavailable inputs. A stopped worker returns **503** with forecast_worker_unavailable using the existing default error schema. |
| GET /api/forecasts/{forecast_id} | **200** returns pending, running, completed with manifest_url, or failed with error.code and error.message. **404** indicates an unknown forecast. |
| GET /api/incidents/{incident_id} | forecast_id identifies the active published forecast, or is null. A replacement job can be pending, running, or failed while an earlier forecast remains active. |

Use scenario_demo_01 for integration. Send initial_observation, forecast_reference_time, forecast_horizon_s, and forecast_step_s. The catalog observation uses source_demo_01, observation_demo_01, and forecast reference time 2026-11-27T12:00:00Z with the prepared wind. For a synthetic scenario, the API also accepts a synthetic_ignition with a GeoJSON Point and observed_at. The optional demo_weather_override requires demonstration_only set to true, wind_speed_m_s, and wind_from_deg.

Poll the ID returned by POST until GET reports completed or failed. Successful reads of forecast and incident state send Cache-Control set to no-store. Display the error state on failure and keep using the previous active forecast, if available. A 409 does not include the ID of the in-progress job. Use manifest_url only for completed responses. The WW-02.2 deployment accepts valid jobs, then reports failed with engine_unavailable while Planner is absent. Fixture bundles are for integration testing.

## Inputs and stored state

- forecast_reference_time is both the model's initial instant and the data cutoff. Revalidation checks catalog source ownership, observation and source availability by the cutoff, historical availability evidence, provenance, and scenario-coordinate bounds. The prepared wind must be valid at that exact instant. A synthetic weather override is registered as its own scoped source. The wind bearing is the direction it comes from, clockwise from north.
- The job stores a separate validated snapshot. Synthetic inputs never modify the scenario catalog. The snapshot persists observations, wind, destinations, graph, and source metadata in SQLite. Optional terrain and land cover references stay in private storage. SHA-256 fingerprints detect changes when the worker opens the snapshot. Treat registered raster files as immutable during computation.
- The output grid has positive integer intervals, an exactly divisible horizon, a maximum of 24 hours, and at most 289 frame times including time zero. The output interval is independent of the internal solver's time step.
- The forecasts table is added to the existing private incidents.sqlite3. It stores job, incident, and scenario IDs, request and snapshot JSON, public status, internal stage, creation/start/finish timestamps, error details, manifest URL, publication receipt, and any separately recorded integrity failure. A partial unique index permits one pending or running job per incident. SQLite transactions guard stage transitions and update completed status and the active incident pointer together.

## Execution and engine contracts

StartForecast validates the request. ForecastOrchestrator persists pending before the HTTP handler returns. The FastAPI lifespan recovers existing state and starts one thread that claims pending jobs in insertion order. The thread runs Detection → Forecast → Planner → Validation → Publication. The request handlers and computations run outside the FastAPI event loop. Independent incidents can wait in SQLite. An engine error fails only the current job. Shutdown waits for the current job and leaves unclaimed jobs pending.

The worker handles recoverable SQLite errors during claim, job updates, and finalization. The initial retries wait 0.1, 0.25, and 0.5 seconds. If those retries fail, the worker logs that processing is paused and checks for recovery every five seconds after each failed check. These delays are in addition to SQLite's own busy timeout and can be interrupted by shutdown. Before claiming more work, the worker reconciles any running job and records any in-memory stage failure it was unable to save. If the process exits before that failure can be saved, startup recovery uses the durable job and publication receipt to determine the outcome. SQLite writes require an available database.

An unrecoverable worker error is logged with its traceback. Forecast admission closes until the backend restarts, and previously accepted jobs stay durable. The existing /api/health endpoint remains a liveness check. A distinct worker-aware readiness signal would require a separate API proposal.

The Protocol definitions in backend/app/engines/contracts.py use existing geodata and scenario models. Implementations can be called directly with typed Python values.

1. **DetectionEngine** receives HazardInputs, the selected Observation, and the UTC reference time. Return the initial spatial hazard state, spread seeds, confirmed burned observations, coverage, source IDs, provenance, and limitations. Preserve burned observations as separate evidence. Select seeds from evidence that supports active spread.
2. **ForecastEngine** receives DetectionResult, HazardInputs, and ForecastConfig. Return an arrival field with a metric CRS, geographic coverage bounds, reference time, horizon, output frames in longitude/latitude order, and model identity, provenance, and limitations. Sampling uses projected metres in the stated CRS. It yields ModeledArrival with elapsed seconds, no_arrival_within_horizon, or insufficient_data. The contract supports isotropic and anisotropic implementations through the same interface.
3. **PlannerEngine** receives ForecastResult, the same directed RoadNetwork, eligible destinations, and ForecastConfig. Return a Road Clock entry for every directed edge, with the edge ID, availability status, and arrival time and offset where known. Downstream routing can use the unchanged graph for traversal costs and geometry. The result types also allow optional per-node deadlines and aggregate network counts. Only forecast-wide Manifest 1.0 data is published. Future personalized requests consume the published forecast separately.

Implement and test each engine in its own module. When integrating an implementation, supply its callable in the corresponding detection, forecast, or planner field of Engines at create_app in backend/app/main.py. The default composition registers Detection and the analytical Forecast Engine. Execution requires all three engines for a publishable result, and test doubles are limited to test code. Forecast records its scientific metadata in the private forecast_science table before Planner. A single healthy process handles the queue. Deploy one Uvicorn worker and one backend replica. A process pool, distributed claims, and automatic replay of interrupted computations are outside this deployment. [Detection Engine](DETECTION_ENGINE.md) · [Forecast Engine](FORECAST_ENGINE.md)

## Publication and recovery

WHICH_WAY_PUBLIC_ARTIFACTS_DIR selects the public storage root. In the container it is /var/lib/which-way/artifacts. Tests can inject separate paths, and app creation rejects overlapping private and public paths.

The publisher writes explicitly allowed files to .staging/{forecast_id}. It validates Manifest 1.0, GeoJSON, artifact names, identifiers, references, provenance, frame and arrival times, and consistency between files. It rejects links, traversal, duplicate names, missing layers, and files absent from the manifest. The two Draft 2020-12 schemas are packaged byte-for-byte from contracts/schemas because the backend image builds from the backend directory. Refresh both packaged files from the canonical copies when schemas change. A backend test checks exact equality. jsonschema supplies runtime schema validation, referencing resolves packaged references locally, and rfc3339-validator checks date-time formats without network access.

After validation the worker saves a SHA-256 receipt in SQLite. It verifies the staged bytes against that receipt, then atomically renames the finished directory to forecasts/{forecast_id} on the same volume. Published IDs are immutable. Before each finalization attempt the worker reads the durable receipt and verifies the published bytes. It retries the SQLite transaction that marks the job completed and activates it for the incident. The directory is published once and the engines run once. The ready directory can exist before its URL appears in the API, including during a database outage.

| State at restart | Recovery |
| --- | --- |
| pending | The worker claims and executes the job from its stored snapshot. |
| running with an incomplete or unverifiable publication | The job fails with job_interrupted. Unknown directories and interrupted staging files are preserved for inspection. |
| running with a final directory matching its durable receipt | Recovery completes and activates the job in one transaction. |
| completed with missing or altered artifacts | Recovery records the integrity failure separately from the completed result. Forecast GET returns artifact_integrity_error. If the damaged forecast is active, recovery checks earlier completed forecasts from newest to oldest against their SHA-256 receipts and records any further damage. A single transaction flags the damaged records and selects the first verified predecessor, or clears the pointer and returns the incident to created. The pointer changes only if it still identifies the damaged forecast. Known corrupt directories are moved to hidden .quarantine when possible. |

Forecast GET checks completed bundles against the stored receipt, so integrity failures can also be detected between restarts. Static responses already cached by a client may remain cached until their configured expiry. Recovery covers process interruption on the single backend host. It does not provide a distributed or power-loss durability guarantee. Manifest 1.0 accepts observed and synthetic source provenance and all-synthetic layers for synthetic scenarios. Bundles whose input source provenance cannot be represented in 1.0 fail validation. Manifest 1.1 and evacuation analytics require separate adoption.
