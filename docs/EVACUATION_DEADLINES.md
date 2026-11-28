# Evacuation Deadline Map

The Deadline Map is experimental operator planning evidence. It reports the latest supported **whole UTC second** at which a driving trip can begin from each node of the pinned Road Clock graph. Operators should use it to see where modeled access is disappearing. Citizen guidance should direct people to current authority instructions and should never suggest waiting until a modeled deadline.

## Directed reverse search

Let `H` be the forecast horizon, `τ` the positive directed edge traversal time, `C` the private conservative hazard-arrival lower bound, and `m` the configured routing margin. Represent a label by a time and an inclusion flag. An edge with certified absence through `H` has an inclusive exit bound of `H`. A predicted edge has exit bound `min(H, C − m)`. The hazard bound is open, so the minimum is open when it ties the horizon. Independent burned-area and driving-access restrictions always apply. Already affected edges are closed.

Initialize eligible destinations at their latest covered node time. A destination must attach to a unique node using the same coordinate policy as Adaptive Routing. Officially verified destinations and demonstration destinations in synthetic scenarios are eligible. For a zero-edge trip, a supported incident edge supplies coverage evidence for the node up to that edge's bound. Use the maximum supported bound if several incident edges cover it. A destination without local road evidence cannot establish a zero-edge deadline. This is an estimate of modeled arrival at the node. It supplies no evidence about shelter or conditions while remaining there.

Process the largest unsettled label first and inspect each incoming edge `u → v`. Its candidate for `u` is the minimum of `L(v)` and the edge exit bound, minus `τ`. Keep the largest candidate, preferring an inclusive endpoint on a tie. Time strictly decreases along each reverse step because traversal times are positive. Smaller downstream labels cannot improve a predecessor already reached through a larger label. Exact rational arithmetic uses the same finite travel times, margin and lower bounds as the forward search. The upper hazard bound and rounded public Road Clock fields do not enter the calculation.

Convert the continuous bound to the absolute UTC clock before rounding. For an open bound use `ceil(L) − 1`. For an inclusive bound use `floor(L)`. Publish only seconds on or after reference time and at or before `H`, including when the forecast reference has fractional seconds.

## Uncertainty

Compute a second reverse search that permits otherwise admissible unknown edges through the forecast horizon. The optimistic search retains known finite deadlines, all access restrictions and the full horizon. An isolated eligible destination can be seeded only in the optimistic pass. If there are eligible destinations with unresolved attachments, the optimistic pass treats graph nodes as possible destination attachments using their optimistic local coverage. If no eligible attachment can be resolved, the layer reports insufficient data.

- `deadline_known` means the supported and optimistic searches agree on the latest whole-second departure.
- `no_route` means neither search supports any whole-second departure in the forecast window.
- `insufficient_data` means that unresolved evidence can change the whole-second result or that the graph evidence is unavailable.

When unknown edges change a continuous bound but cannot change its latest whole second, the whole-second result is supported. Unresolved results carry a null `latest_departure_time`.

## Controls and publication

For the directed control A → B → D, traversal takes 2.5 s and 3.5 s. A hazard bound of 76 s on B → D and a margin of 60 s give an open exit limit at 16 s. A's open departure bound is 10 s, so its last supported whole second is 9. B's last supported second is 12. The forward search accepts those times and rejects one second later. A separate equal-time control yields 9 s for a strict 10 s bound and 10 s when another eligible destination supplies an inclusive 10 s bound.

Manifest 1.1 preview publishes exactly one WGS84 Point per graph node in `evacuation-deadlines.geojson`. The manifest advertises the `evacuation_deadlines` role with `temporal.kind: latest_departure`. Before publication the backend verifies the layer against the prepared schema and the forecast's directed graph, including node identity, position, provenance, sources and the forecast clock. Every bundled file is covered by the publication receipt. [Preview setup and API examples](INTEGRATION.md)
