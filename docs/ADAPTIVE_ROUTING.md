# Adaptive time-constrained routing

WHICH WAY is an experimental decision-support prototype. `POST /api/routes` evaluates a driving request for one completed forecast of the specified incident. A supported route uses only the prepared road graph and the pinned model evidence. It does not establish live road safety or on-site conditions at a destination. Follow current instructions from authorities.

## Pinned inputs and endpoints

The backend checks incident ownership, completion, publication integrity, and the sealed private Road Clock record. The same verified snapshot supplies directed topology, traversal times, lengths, geometry, scenario type, and destinations. A completed forecast remains usable by ID after a replacement activates. Routing takes its inputs from that snapshot and Road Clock. Origin coordinates and personalized results stay out of the database and public artifacts.

MVP endpoint attachment requires exact equality of the WGS84 longitude and latitude with a single stored graph node. Coordinate rounding, nearest-node snapping and access paths outside the graph are outside this policy. Off-network or ambiguous positions produce `insufficient_data`. A request that is already at an eligible destination yields the same status because the available evidence provides no on-site assessment and there is no driving LineString to return. Destinations must be officially verified or marked as demonstrations for a synthetic forecast. With no destination ID, the backend searches all eligible and uniquely attached destinations. If a supported path is unavailable and an eligible destination cannot be attached, the outcome stays insufficient.

The prepared graph carries driving directions. Included OSM edges are checked against their original way direction using the existing access rules. For edges without original OSM way direction, direction-specific tags apply to the stored edge orientation. Mapped restrictions and conditional access follow the graph preparation policy. Turn relations, live traffic, unreported closures, and congestion are outside the model.

## Earliest-arrival search

For a directed edge with fixed positive travel time `τ_e`, its exit is `entry_e + τ_e`. Every exit must be at or before the forecast horizon `H`. For a predicted hazard, the exit plus the configured temporal margin must be strictly below the private conservative lower bound `C_e`. An exit whose buffered time equals the bound fails. The upper bound and public rounded hazard offset provide no passage permission. The covered-without-arrival state permits traversal through `H` subject to the driving restrictions. Already affected, unknown, and burned-restricted edges are excluded from the actual route. Burned-area restrictions take precedence over every Road Clock status.

The forward Dijkstra search labels each node by its earliest feasible arrival. With positive fixed traversal times and monotone closures, any continuation feasible at a later arrival is feasible at an earlier arrival. This makes one label per node sufficient and the first settled goal optimal among the attached destinations. Heap ties use node ID, outgoing edges are evaluated in edge-ID order, and an equal-time relaxation retains the first predecessor. Multiple eligible destinations at the same node use the lowest destination ID.

The backend replays the reconstructed edges in forward order to check continuity, access, each exact exit, the burned restriction, and the final arrival label. It preserves each edge's original intermediate WGS84 coordinates and removes only the duplicate junction between consecutive edges. The sum of the stored lengths supplies distance.

The search and replay use exact rational arithmetic for the stored binary floating-point values and the supplied UTC timestamp. Public `duration_s` rounds the total up once, and the public ETA adds those whole seconds to the original departure. The public ETA can be up to one second later than the internal arrival bound and does not change edge eligibility. For every traversed edge with a known finite hazard arrival, compute `C_e − exit_e`. Report the smallest of those values without subtracting the configured margin, with conservative rounding to the public number representation. Omit the field when no traversed edge has a known finite arrival.

Set `WHICH_WAY_ROUTING_MARGIN_S` in the backend process environment before startup to configure the finite, nonnegative margin. The default is 60 seconds. This demonstration value is independent of the Road Clock exposure radius and has no empirical calibration.

An origin that equals a unique graph node is used as is. Any other origin, such as a tapped map point or a GPS fix, attaches to the nearest node with at least one outgoing drivable edge within `WHICH_WAY_ROUTE_ATTACH_M` metres (default 1500, range 0 to 5000, 0 disables attachment). Distance is planar in the scenario metric CRS and compares at millimetre resolution, with ties broken by node ID. A node with an outgoing edge that is neither burned-restricted nor affected at departure is preferred over a nearer node whose outgoing edges are all restricted or affected, so a start inside the fire area still attaches and receives the hazard outcome. The straight access leg to the attached node is not part of the road graph, so the Road Clock does not evaluate it against the hazard. The result reports `origin_attachment_m` and a warning. Geometry, `distance_m`, `duration_s` and the ETA cover only the graph path from the attached node. No candidate within the distance yields `insufficient_data` with an `origin_outside_road_network` reason. The Citizen map draws the access leg as a dashed line.

## Travel modes

`travel_mode` is `driving` or `walking`; the result echoes it. Driving uses `travel_time_s` on edges whose `modes` include `driving` and that pass the access rules. Walking uses `walking_time_s` (prepared at 1.2 m/s) on edges whose `modes` include `walking`, so footpaths that cars cannot use are available and car-only roads are not. Origin attachment picks the nearest node with an outgoing edge usable by the requested mode.

Both modes read the same Road Clock exposures, burned-area restrictions, horizon and destination safety classification (location-based). The configured temporal margin is the same for both: it buffers the uncertain hazard timing, not the traveller, and walkers already face every deadline earlier because their exits come later. Terrain, smoke, crowding and fitness are not modeled; walking results carry a warning to that effect. The published evacuation deadlines remain driving-only.

A graph prepared before walking support has no walkable edges. Walking then returns `insufficient_data` with risk code `mode_not_supported` rather than `no_route`.

`POST /api/routes/options` takes the same body without `travel_mode` and returns `{driving, walking}`, each identical to the corresponding single request, so a client can show the alternatives side by side.

## Outcomes

| Outcome | Evidence |
| --- | --- |
| `route_found` | A complete supported path passed replay within the forecast and has a driving geometry. |
| `no_route` | Known directed connectivity, access, and closures rule out a path to the eligible destinations. |
| `insufficient_data` | The pinned result, endpoint attachment, or time and coverage evidence cannot establish a path or rule one out. |

When the supported search fails, a second reachability search relaxes unknown coverage and the horizon while retaining directed access, burned restrictions, affected closures, positive travel times, and all known finite deadlines. An optimistic path changes the outcome to `insufficient_data`. Its geometry is never returned. When even that search fails and the destinations are resolved, the outcome is `no_route`. Requests outside the departure window and completed forecasts with unavailable integrity evidence return `insufficient_data` directly. Missing resource IDs return 404, ownership mismatch or incomplete jobs return 409, and malformed inputs return 422. Route responses carry `Cache-Control: no-store`.

## Reproducible control

The four-node directed control graph in `backend/tests/test_routing.py` starts at A at second zero and targets D with a 60 s margin.

| Search | Directed path | Exact duration | Result under the hazard constraints |
| --- | --- | ---: | --- |
| Ordinary fastest-path Dijkstra | A → B → D | 20.50 s | B → D exits at 20.50 s. Its buffered exit of 80.50 s misses the 75.50 s lower bound by 5.00 s. One of two edges violates the constraints. |
| Adaptive Dijkstra | A → C → D | 30.75 s | C → D exits at 30.75 s. Its 100.50 s lower bound leaves a raw margin of 69.75 s. Both edges satisfy the constraints. |

Run the control and the real API integration from the backend directory with `python -m pytest tests/test_routing.py tests/test_routes_api.py`. The real synthetic demo uses the sealed forecast at a 3600 s horizon. At the reference time, the two-edge route covers 1315 m with an internal duration of 131.5 s and a public duration of 132 s. The integration tests verify the serialized route against the canonical and generated OpenAPI contracts, and check that a replacement forecast does not alter an earlier pinned route.
