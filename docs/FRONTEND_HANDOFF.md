# Frontend handoff

WHICH WAY is an experimental decision-support prototype. Use `scenario_demo_01` for the reproducible synthetic integration. The Vue bootstrap provides Operator and Citizen routes, a shared map and a health check. The backend supplies the live operations below. [Canonical OpenAPI contract](../contracts/openapi.yaml)

## Operations

| Availability | Method and path | Result |
| --- | --- | --- |
| LIVE | `GET /api/health` | Backend health, HTTP 200 |
| LIVE | `GET /api/scenarios` | Available scenarios and configured sources |
| LIVE | `GET /api/scenarios/{scenario_id}` | Initial observations, synthetic starts, and evacuation destinations |
| LIVE | `POST /api/incidents` | New incident, HTTP 201 |
| LIVE | `GET /api/incidents/{incident_id}` | Persisted incident state, with a null forecast ID before the first publication |
| LIVE | `POST /api/incidents/{incident_id}/forecasts` | Accepted calculation and forecast ID, HTTP 202 |
| LIVE | `GET /api/forecasts/{forecast_id}` | Calculation state and, on completion, the manifest URL |
| LIVE | `POST /api/routes` | Driving route evaluation for a specific forecast |
| PREVIEW · OPERATOR | `POST /api/routes?include_explanation=true` | Adaptive result with fastest, static and adaptive comparisons on a preview backend |
| LIVE · DEMO ONLY | `POST /api/alerts/encode` | Encoded Galileo EWSS demonstration message |
| LIVE · DEMO ONLY | `POST /api/alerts/decode` | Decoded Galileo EWSS demonstration message |
| OUT OF SCOPE FOR WW-07 | `POST /api/sos` | Optional synthetic SOS contract |
| OUT OF SCOPE FOR WW-07 | `GET /api/sos?incident_id=…` | Optional private SOS list contract |

**PREVIEW** requires an explicitly configured preview backend. The canonical response remains the default. **DEMO ONLY** identifies simulated integrations, including the local alert handoff. Label synthetic evidence separately. [Contract extensions and proposals](../contracts/WW-01.1A_PROPOSAL.md) · [WW-07 integration](INTEGRATION.md)

## Operator Dashboard

Keep the map primary. Use the side panel for incident and forecast selection, provenance, coverage, and road access. Compare adaptive, static, and fastest routes in the same decision context. Treat evacuation deadline cells as planning evidence and label their temporal coverage.

1. Load scenarios, then the selected scenario detail. Label historical, current, and synthetic scenarios. Show the configured sources, which may be empty, and label demonstration destinations.
2. Create an incident with `scenario_id`. Use the returned `incident_id` for forecast creation and for the Citizen Interface demo link or configuration.
3. Submit the initial observation, reference time, horizon, and output step. Select a catalog observation by source and observation ID, or use an explicitly synthetic ignition with a point and timestamp. Prefill the reference time from the scenario. Use a reference time at or after both the observation and its documented availability. The positive integer step must divide the horizon. Weather overrides apply only to synthetic scenarios and must carry `demonstration_only: true`.
4. Poll forecast status by the ID returned in the HTTP 202 response. Use fresh status reads and allow one in-flight poll. A two-second interval is a reasonable UI default. Stop on navigation, cancellation of UI polling, `completed`, or `failed`. Show stage labels for `pending` and `running`. Refresh or retry failed network requests without resubmitting the forecast. A 409 from creation means the incident already has a calculation in flight.
5. On completion, fetch `manifest_url`, verify the forecast ID, and load the advertised layers. Refresh the incident state for the active forecast ID. An incident starts as `created` with a null `forecast_id` and becomes `active` on its first successful publication. Pending and failed replacements leave the previous completed forecast active. A failed job exposes `error.code` and `error.message`.
6. The P0 alert form creates and previews a local demonstration message. Display `demonstration_only` on encode and decode views. Keep the trace of the selected CAMF issue and reference time with the encoded payload.

## Action-first Citizen Interface

For WW-DESIGN-02, design the next-action card before the map. Use one primary action per state, short instructions, and progressive disclosure for supporting details. A browser link opens the experience without installation or registration. Provide semantics, keyboard navigation, visible focus, readable contrast, concise accessible announcements, and text-only guidance independent of MapLibre. Keep authority information and access to emergency help available throughout. Calm Mode reduces the amount of information presented at once and keeps the instruction, state, source, and help visible.

The TypeScript Action Engine is a local deterministic state transition module. It derives the next view from the current event, connection, version, freshness, and structured backend outcome. Use approved declarative copy for emergency instructions and keep LLM-generated text out of the guidance flow. Mathematical evaluation belongs to the Planner Engine. Keep UI states separate from REST enums.

| UI state | Primary presentation |
| --- | --- |
| `alert_received` | Show the source and open the incident guidance. Label simulated alerts explicitly. |
| `location_required` | Ask for location when needed and offer a manual option if permission or positioning is unavailable. |
| `forecast_unavailable` | Show the missing forecast state and direct the person to authority information and retry as appropriate. |
| `route_available` | Present the current driving action and destination with model and freshness context. |
| `evacuating` | Keep the current text instruction visible. A map provides optional context. |
| `route_invalidated` | Remove the older route recommendation and offer the current guidance or a refresh. |
| `no_route` | Show that the available evidence rules out a model-supported driving route. Keep official help visible. |
| `insufficient_data` | Explain that coverage or inputs cannot resolve the outcome and surface official guidance. |
| `assistance_required` | Surface emergency help and its source. Identify any SOS simulation explicitly. |
| `arrived` | Acknowledge arrival when confirmed. Preserve access to authority guidance. |
| `connection_lost` | Make the connection loss explicit and offer to reconnect. Mark previously loaded text as last known. |
| `data_stale` | Mark the forecast stale, withhold its live route recommendation, and offer updated guidance. |

Version mismatch, lost connection, and stale data take priority over route-available or evacuating presentation. Keep help available in all states. Choose one primary action even when several signals are present. Reserve driving actions for driving responses. For unsupported modes, keep authority information and help available. Present model deadlines to operators as analytical context. Citizen copy should direct people to current authority guidance without suggesting that they wait until a modeled deadline or promising a safe route.

### Request flow

1. Receive the `incident_id` from the demo link or configuration. Fetch the incident and, if needed for destination selection, its scenario detail. Handle a null `forecast_id` with a forecast-unavailable state.
2. Fetch the active forecast and its manifest. Maintain one displayed forecast ID across all public layers. Show observation freshness alongside the forecast reference time and creation time.
3. Submit the origin as a GeoJSON Point, the departure time, `travel_mode: driving`, and the active incident and forecast IDs. Use the manifest's evacuation points for destination selection when available. Send the chosen `destination_id` or omit it to let the backend select a destination available to the pinned forecast. For historical or synthetic playback use a departure time on the scenario clock.
4. Render `route_found` as a LineString with its destination, distance, ETA, warnings, and any modeled time margin. Display the destination's verification status. `no_route` means the evaluation found no admissible route with the available evidence. `insufficient_data` means coverage or inputs cannot support a decision, including departures or prospective routes beyond the forecast window. For both outcomes, clear the route overlay and show the reason and warnings.
5. Refetch incident state when revisiting or refreshing the map. When the active `forecast_id` changes, clear the old personalized route, load the new forecast and layers, and recompute the route for the current request inputs. Discard responses for earlier selections, including late network responses.

Driving is the single P0 travel mode because Road Clock evaluates a road graph. Walking, cycling, and public transport require separate graph-access and speed assumptions. Route results are model estimates. Burned areas require separate admissibility evidence before any crossing can be recommended.

## Manifest and map layers

The publisher exposes `/data/forecasts/{forecast_id}/manifest.json` and its referenced files. Manifest `1.0` is the default. Manifest `1.1` preview exposes the deadline addition for new forecast IDs. Dispatch by `schema_version` and keep 1.0 fixtures working. A synthetic fixture can set `model: null`. A computed forecast identifies the actual model and version. [Artifact formats and compatibility](../contracts/WW-01.1A_PROPOSAL.md)

Each layer declares a unique ID, title, role, format, URL, provenance values, and source IDs. Timed layers also declare `temporal.kind`. Version 1.0 exposes at most one layer per role and requires a hazard forecast layer. Other roles are available when published. Explain missing layers with manifest limitations. Use semantic roles for MapLibre styling. GeoJSON is the P0 browser format.

| Role | Geometry | Display fields |
| --- | --- | --- |
| `observations` | Point, Polygon, or MultiPolygon | `source_id`, `observed_at`, `received_at`, `observation_type`, `provenance`. Style thermal anomalies, active fire, burned area, and synthetic ignition distinctly. |
| `hazard_forecast` | Polygon or MultiPolygon | `forecast_id`, `valid_at`, `offset_s`, `result_type`, `provenance`. This layer displays model-output shapes or explicitly synthetic substitutes in fixtures. |
| `road_clock` | LineString | `edge_id`, `forecast_id`, `hazard_arrival_time`, `seconds_to_hazard`, `availability_status`, `provenance`. |
| `evacuation_points` | Point | `destination_id`, `name`, `source`, `provenance`, `verification_status`. Only `officially_verified` indicates documented official confirmation. |
| `evacuation_deadlines` · 1.1 preview | Point | `node_id`, `forecast_id`, `status`, `latest_departure_time`, `provenance`. Use `temporal.kind: latest_departure`. |

The [GeoJSON schema](../contracts/schemas/geojson.schema.json) discriminates its FeatureCollections by their `role` foreign member. Each collection carries its `forecast_id`. Read URLs from the matching manifest and check that layer role and version match. An empty collection can represent missing feature coverage. Personalized routes and SOS remain in private API flows, outside the manifest and public storage.

### WW-07 frontend work

1. Add a version-aware manifest reader. On a coordinated preview deployment, load the URL advertised for `evacuation_deadlines`. Check the forecast ID in the collection and every feature. Style `deadline_known` as a time, `no_route` as excluded, and `insufficient_data` as unresolved. The synthetic 3600 s run at a 60 s margin reports `demo_node_1` at `2026-11-27T12:35:10Z`.
2. Keep comparison controls in the Operator view. Send the existing route body to `/api/routes?include_explanation=true` only when the preview is available. The response adds `explanation.destination_id` and three `comparisons`. At departure `2026-11-27T12:35:11Z` from demo node 1, Fastest reports `no_route` with a computed duration of 132 s and blocker `hazard_deadline` on `demo_edge_2_3`. Display the constraint when supplied. If the object is absent, keep standard route rendering.
3. In the Citizen view, consume the `incident_id` query from `/citizen?incident_id=…`, fetch the incident, and request the ordinary adaptive response for its active forecast. Keep deadlines and the analytical baseline results in the Operator view. Keep the demo link independent from CAMF bytes.

Use the rollout proposal and the HTTP examples to implement and test both manifest versions and response shapes. [Concrete preview responses and rollout proposal](INTEGRATION.md)

### Timeline

- Use `forecast_reference_time` as offset zero. Display offsets `0, forecast_step_s, …, forecast_horizon_s`. `valid_at` must equal the reference time plus `offset_s`. Group polygons by offset and fetch the hazard layer once per forecast. If a frame supplies no polygons, show the coverage gap without inferring an all-clear. Keep observation timestamps distinct from forecast frames and use observation provenance in the layer legend.
- Treat Road Clock statuses as relative to the reference time. `already_affected` has zero seconds to hazard and an arrival time at or before the reference time if known. `predicted_affected` has a positive offset through the horizon and an arrival time equal to reference time plus that offset. For a selected frame at or after that arrival, color the segment as affected.
- `not_affected_within_horizon` and `unknown` both have null arrival and offset fields. Present them separately and limit the display to the published horizon. These statuses convey modeled coverage and uncertainty. Use the backend for route decisions.

### Provenance and publication

`observed_at` dates the observation. `received_at` records when inputs became available to the forecasting workflow. `forecast_reference_time` is the simulation origin and input cutoff. `created_at` timestamps calculation creation. `hazard_arrival_time` is a modeled estimate. In source metadata for a snapshot, `observed_at` and `received_at` are the latest corresponding times among records used from that source. Preserve a real source's name and stable dataset ID or link.

Use only inputs whose observation and availability times are at or before the reference time for retrospective forecasts. An input without documented historical availability cannot support a retrospective run. Later inputs require a new forecast cycle and ID with a suitable cutoff. Display `observed`, `modeled`, and `synthetic` provenance explicitly.

1. Backend calculates the forecast and stages files on the public volume's filesystem in a path excluded from HTTP serving.
2. Validate the files, metadata, cross-file IDs, and manifest links. Publish the artifacts atomically with the manifest last, or atomically rename the entire ready directory.
3. Once the manifest and every referenced file are visible at their final URLs, return `completed` and make this the incident's current forecast. Keep the published directory immutable.
4. Frontend retrieves the manifest from `manifest_url` and loads only the advertised artifacts for that version.

## Errors and P1

Handle loading, empty data, transport errors, and HTTP errors separately. API errors use `error.code` for branching and `error.message` for display. Treat a missing or invalid manifest, mismatched forecast IDs, and failed layer downloads as unavailable data. Keep an explicit synthetic-data indicator in mock mode.

P1 SOS accepts synthetic test coordinates and stores them in private backend storage. The operator list requires server-side authentication and authorization for the requested incident. Leave the feature disabled until these checks exist. Use synthetic test locations throughout development and demonstration. P0 does not depend on SOS.

## Galileo EWSS demonstration

The API targets CAMF Issue 1.2 for a forest-fire demonstration with an ellipse and a supported evacuation instruction. The API uses the CAMF ellipse orientation from east toward north. Send onset on a UTC minute boundary and a reference timestamp for resolving the CAMF week. Pass the same reference to decode. Encode accepts an expected duration in seconds. Decode returns a duration band because CAMF encodes ranges. Treat the Base64 field as opaque.

The backend implementation must select and verify a test profile for provider, region, severity, instruction mapping, quantization, and byte packing against the official specification. Positive encoding and round-trip vectors remain open until that verification. Encode and decode run locally for demonstration. The separate demo link or QR code opens the Citizen Interface with the incident context. Keep the simulation label visible from warning preview through arrival. [Official CAMF Issue 1.2](https://www.gsc-europa.eu/sites/default/files/sites/all/files/EWSS-CAMF_in_force.pdf)

## Local integration

- Use same-origin `/api/` and `/data/` requests. Proxy `/api/` through Vite to the backend for live operations. In development mock mode, explicitly serve fixture responses for planned operations and mount `contracts/examples/forecasts/` at `/data/forecasts/`.
- The built-in live scenario is `scenario_demo_01`. Keep its synthetic provenance and demonstration destination visible. EMSR435 is a historical data candidate. It appears in the catalog only when a complete, cutoff-validated input bundle is available. [Input preparation and limitations](GEODATA.md)
- [HTTP fixtures](../contracts/examples/api.json) contain named cases keyed by scenario or outcome. Use the case's `request` and `response` values as the JSON bodies. The `operation_id`, `parameters`, and `status` fields describe their HTTP context. The replacement forecast fails on purpose, leaving the original active. The EWSS fixtures cover an encode request and a deliberately invalid decode payload.
- In deployment, Nginx serves the UI and the read-only public artifact mount. It proxies `/api/` to FastAPI over the internal Docker network. See the [deployment plan](DEVELOPMENT.md#frontend-integration).

With the backend running locally, the Operator Dashboard can exercise the live flow in PowerShell:

```powershell
$api = 'http://127.0.0.1:8000/api'
Invoke-RestMethod "$api/scenarios"
Invoke-RestMethod "$api/scenarios/scenario_demo_01"
$incident = Invoke-RestMethod "$api/incidents" -Method Post -ContentType 'application/json' `
  -Body '{"scenario_id":"scenario_demo_01"}'
Invoke-RestMethod "$api/incidents/$($incident.incident_id)"
```

Use the returned ID for the Citizen Interface. WW-01 incidents stay in `created` state, including after a backend restart. A missing scenario or incident returns HTTP 404, and invalid requests return HTTP 422. Both use the standard `error` object.
