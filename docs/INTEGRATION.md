# WW-07 integration preview

WHICH WAY is an experimental decision-support prototype. The integration uses the explicitly synthetic `scenario_demo_01`. Its ignition, wind, roads and downstream model results are synthetic. The current frontend is a Vue bootstrap with an Operator and Citizen page. The backend supplies real REST responses and artifacts to connect in those views.

## Compatibility

The standard deployment publishes Manifest 1.0. Set `WHICH_WAY_EVACUATION_PREVIEW=1` in the **backend process environment** of a local or coordinated preview deployment to opt new forecasts into Manifest 1.1. In Docker, pass this variable to the backend container through a local Compose override or equivalent deployment setting. The forecast snapshot pins preview selection and the value of `WHICH_WAY_ROUTING_MARGIN_S` at admission. A queued forecast keeps its selected version after restart. Routes for a completed preview forecast reuse its pinned margin, even after a configuration change. An earlier 1.0 bundle keeps its ID and bytes. Compute a new forecast to preview 1.1 for an existing incident.

The preview publishes only the deadline addition to the existing 1.0 roles. A 1.1-aware client dispatches by `schema_version`, finds the deadline layer by role, checks the collection and feature forecast IDs, and styles `deadline_known`, `no_route` and `insufficient_data` separately. A 1.0 bundle can have no Deadline Map. In a 1.1 bundle, a representative synthetic feature is:

```json
{
  "type": "Feature",
  "geometry": {"type": "Point", "coordinates": [24.006, 49.01]},
  "properties": {
    "forecast_id": "forecast_demo_01",
    "node_id": "demo_node_1",
    "status": "deadline_known",
    "latest_departure_time": "2026-11-27T12:35:10Z",
    "provenance": "synthetic"
  }
}
```

The forecast ID in this example is illustrative. The deadline value comes from the real 3600 s synthetic run at a 60 s margin. Keep times on the forecast clock and use deadlines in the Operator view. [Deadline model](EVACUATION_DEADLINES.md)

## Route comparison preview

On a preview backend, the Operator can send `POST /api/routes?include_explanation=true` with the existing route request. Only a single literal `true` opts in. The base route result remains the Adaptive Routing result. Both the ordinary response and the opt-in response carry `Cache-Control: no-store`. A deployment with the flag disabled returns the ordinary response even if this query is present. Gate the Operator control to the preview deployment and tolerate an absent `explanation`.

The response adds `explanation.destination_id` and three `comparisons` records. All three use one destination and the original request's pinned forecast, origin, departure and driving mode. Use the Adaptive winner when it exists. For an unavailable route, use the requested destination or the lexicographically first eligible attached destination. When a common request context cannot be resolved, use `not_evaluated` and omit the destination and diagnostics. The adaptive comparison for a selected single destination can differ from the aggregate unavailable response when the original request had several candidates.

- **Fastest** uses directed travel times and preserves independent driving and burned-area restrictions.
- **Static** also applies Road Clock closures effective at departure, using the conservative clock for modeled closure times. Future modeled closures do not influence its path choice.
- **Adaptive** uses the normal time-constrained search and replay. This is the only candidate used for route guidance.

Re-evaluate each baseline's computed path under the complete adaptive constraints. Duration is the rounded-up total even for a rejected baseline. The optional signed `minimum_time_margin_s` is the smallest raw hazard lower bound minus edge exit, without subtracting the configured margin. The first blocker is the first violated constraint encountered along that candidate. Exit timestamps round up to a microsecond and hazard lower bounds round down for display. Decisions use the exact times. A graph search with no candidate omits the candidate diagnostics.

At `2026-11-27T12:35:11Z` from demo node 1 to demo destination 1, the actual preview includes this record:

```json
{
  "strategy": "fastest",
  "outcome": "no_route",
  "duration_s": 132,
  "minimum_time_margin_s": 59.01042938232422,
  "first_blocking_constraint": {
    "code": "hazard_deadline",
    "edge_id": "demo_edge_2_3",
    "exit_time": "2026-11-27T12:37:22.500000Z",
    "hazard_arrival_time": "2026-11-27T12:38:21.510429Z",
    "margin_s": 60
  }
}
```

At the preceding whole second, the same request returns an adaptive route. Baseline results are measurements for the Operator. They have no driving geometry in the response and must never replace a citizen recommendation.

The independent four-node control uses one origin, destination and departure. Fastest chooses the 5 s route and encounters an already affected edge. Static excludes that edge, chooses the 20 s route, and fails when its buffered exit equals the hazard bound. Adaptive chooses the 30.75 s route, with a 69.75 s minimum raw margin. An independent burned restriction excludes the 1 s shortcut from all three candidates.

### Canonical OpenAPI rollout proposal

After frontend agreement, document the optional boolean query `include_explanation` on `calculateRoute` with default false. Add optional `explanation` to the properties in both current HTTP 200 variants before the existing `unevaluatedProperties: false` closure. Core response fields, accepted request bodies, status codes and endpoint remain the same. Require `explanation` only when the endpoint honors the true opt-in. The proposed object is closed and requires exactly three comparisons in fastest, static, adaptive order. Define each comparison as follows:

| Property | Schema |
| --- | --- |
| `strategy` | Required. `fastest`, `static` or `adaptive` |
| `outcome` | Required. `route_found`, `no_route`, `insufficient_data` or `not_evaluated` |
| `duration_s` | Optional nonnegative integer |
| `minimum_time_margin_s` | Optional signed finite number |
| `first_blocking_constraint` | Optional closed object. Required `code` and `edge_id`. Optional UTC `exit_time`, UTC `hazard_arrival_time` and nonnegative `margin_s` |

The constraint codes are `horizon_exceeded`, `coverage_unknown`, `already_affected`, and `hazard_deadline`. `explanation.destination_id` is an optional EntityId. A general unavailable `reason_code` and forecast freshness remain separate proposals. The canonical OpenAPI stays on the legacy shapes until agreement. New clients should explicitly opt in and must keep the default parser compatible with Manifest 1.0 and plain route responses.

## Reproduce the integration

1. Start the two-container deployment with preview enabled for this run. Create an incident with `POST /api/incidents` and `scenario_id: scenario_demo_01`.
2. Submit `POST /api/incidents/{incident_id}/forecasts` with the catalog observation `observation_demo_01` from `source_demo_01`, reference `2026-11-27T12:00:00Z`, horizon 3600 s and step 900 s. Poll the returned forecast to completion. Read the manifest and each advertised artifact through Nginx.
3. Submit a driving request using the same IDs, departure at reference time and origin `[24.006, 49.01]`. The route covers 1315 m in 132 public seconds. Repeat the request with the comparison query. The three strategies coincide at this departure. Use the later boundary requests above to reproduce the hazard rejection, or the distinct-strategy analytical control in the backend tests.
4. Perform the local EWSS encode/decode sequence using the same-origin endpoints. Open `/citizen?incident_id=<incident_id>`. The Vue route opens with this query. The current view does not yet use the query to fetch the incident or render guidance. The link stays outside the CAMF payload.
5. Restart the backend with the same volumes. Retrieve the incident, manifest, deadline layer and route again using the pinned forecast ID. SQLite and the receipt retain the completed result.

The historical scenario remains subject to verified source availability, model coverage and input readiness. The synthetic demonstration provides no empirical validation of wildfire evolution, road access or evacuation guidance. [Galileo local demonstration](GALILEO_EWSS.md) · [Frontend integration handoff](FRONTEND_HANDOFF.md)
