# Mathematical requirements

The inputs are the validated `HazardInputs` for one scenario and forecast version. Use projected metric coordinates for distances and buffers, meters per second for wind, and seconds relative to the reference time for calculations. Exchange absolute times in UTC. Every reproducible run records the input versions, cutoff, model configuration, and coverage limits.

## Detection and Forecast Engine

Detection prepares the initial hazard state from supplied observations and their provenance. Keep confirmed active fire, thermal anomalies, and accumulated burned areas separate. Use only inputs whose observation and availability times are at or before the cutoff for historical runs. Burned polygons require a separate interpretation before they can seed a model or constrain travel.

The forecast computes the earliest modeled arrival time `T(x)` at each covered location, relative to the reference time. Keep confirmed observations, modeled outputs, and synthetic inputs attributable throughout. Represent finite arrival, covered with no arrival through horizon `H`, and insufficient coverage as distinct states. The absence of a modeled arrival applies only to the evaluated coverage and horizon.

For a time-invariant positive local speed `v(x, heading)`, arrival at `x` is the minimum travel time from the initial active set. Along a candidate path, integrate distance divided by the local directional speed. Use an isotropic control with a direction-independent speed. Compare it with an anisotropic model that uses documented wind or terrain inputs for directional speed. Both models use the same initial observations, time horizon, and validation subset. Select the solver, resolution, and parameterization in the engine iteration. Record convergence or resolution sensitivity.

## Road Clock

For each directed edge `e`, take the earliest modeled arrival in the metric buffer around its geometry. Document buffer width and sampling or raster intersection rules. Evaluate coverage along the full buffered edge. A known affected edge at the reference time is already affected. Report a predicted arrival when the evidence resolves it, and report covered-without-arrival only when coverage supports the full edge through the horizon. Preserve an unknown state where gaps can affect the result.

## Adaptive routing and validation

For driving edge `e`, let `tau_e > 0` be its estimated traversal time, `C_e` its modeled hazard arrival, and `m_e >= 0` the configured margin. Complete each edge at `exit_e = entry_e + tau_e`. For a known finite hazard arrival require `exit_e + m_e < C_e`. Also require `exit_e <= H`, admissible directed access, and available coverage. A covered edge with no arrival through the horizon is subject to the same horizon and access checks. Apply any independent burned-area restriction before evaluating arrival times. Include a crossing only when independent evidence supports it.

For the MVP, use fixed positive traversal times and monotone closures. Given a departure and the eligible destinations, minimize arrival time over admissible paths. Under these assumptions an earlier feasible arrival dominates a later one at the same node, which permits a forward earliest-arrival search. Validate reconstructed edge exit times against the same constraints. Report the minimum raw modeled margin `C_e - exit_e` over traversed edges with known finite arrivals. Omit it when undefined and record configured buffers separately. Preserve the constraints when candidate paths fail.

- `route_found` means a complete supported path is admissible.
- `no_route` means the available evidence rules out an admissible path.
- `insufficient_data` means unknown coverage, constraints, or an out-of-horizon request prevents a supported determination.

## Evacuation Deadline Map

For each evaluated node, find the latest supported whole-second departure on or after the reference time to an eligible destination. For deterministic positive traversal times and monotone closures, perform a reverse search on the directed graph. Seed each allowed destination with the latest covered arrival bound, limited by its own admissibility and the forecast horizon. An eligible destination can accept a zero-edge trip within its allowed window.

For edge `u -> v`, propagate the lesser of the downstream bound minus `tau_e`, the horizon minus `tau_e`, and any finite `C_e - m_e - tau_e`. Carry open bounds through the reverse search, including strict hazard limits, and retain the largest feasible bound among choices. Resolve tied bounds in favor of an inclusive bound. Round an inclusive bound down to a whole second. For an open bound, use the largest whole second strictly below it. A bound below the reference time supplies no departure window in this forecast.

Report `insufficient_data` when unknown edges or destinations can change the latest departure determination. Report `no_route` when the evidence rules out a departure. Bound known results by the published horizon. Use the map for operator prioritization. A modeled deadline never instructs a citizen to delay departure.

## Network analytics and route explanation

- **Critical Road Identification.** At a fixed evaluation time, compare the baseline with the result of removing one candidate edge or an explicitly defined group. Use a bounded candidate set for the MVP. Count previously reachable control nodes that lose directed connectivity separately from nodes that remain connected but cannot meet the deadline. Track newly unknown cases separately. Keep destination eligibility and the evaluated node set fixed.
- **Evacuation Resilience Index.** Use a fixed set of eligible control nodes, with equal weights in the MVP. At the stated time divide the number with admissible routes by the total eligible count. Report the reachable, no-route, and unknown counts separately. The resulting fraction describes sampled graph nodes. Population estimates would require separate data and weighting.
- **Explainable Routing.** Compare fastest unconstrained, static-restriction, and adaptive routes on the same forecast, origin, selected destination, departure, and travel mode. Evaluate each computed comparison against the time constraints. Report its status and the actual rejecting constraint, including the edge and model times when available. Present baselines as analytical comparisons. The adaptive result determines route eligibility.

## Reproducible validation

- For hazard arrival, measure absolute error where observations resolve a time and record interval bounds where they do not. Compare spatial overlap at matched timestamps and coverage. Keep validation observations distinct from model inputs.
- For routes, report duration, minimum modeled margin, and the fraction that violates the edge-exit constraints. Reachability metrics report the control-node fraction and unknown count at the same evaluation time.
- Record wall-clock compute time, configuration, graph and raster sizes, and sensitivity to propagation speed, wind, buffer size, time margin, and traversal speed. Validate deterministic toy cases before larger synthetic and cutoff-eligible historical runs.
- Report measured values and failure cases as results become available. Reproduce legacy proof-of-concept ideas through new implementations and tests.
