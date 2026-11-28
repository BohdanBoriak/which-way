# Road Clock

## Scope

WHICH WAY is an experimental decision-support prototype. Road Clock estimates the earliest modeled fire arrival anywhere in a metric exposure tube around each directed road edge. It uses the continuous WW-02.2 ArrivalField and the original forecast snapshot road graph. The analysis keeps road geometry, direction, and traversal costs intact. The default 30 m radius is a demonstration parameter measured from the centerline. It carries no implication about safe distance or real-world traversability.

## Complete road geometry and buffer

Project every road vertex into the forecast UTM CRS. Between vertices, apply the Forecast Engine rule of approximately 500 m projected chord spacing with interpolation in geographic coordinates. The resulting metric polyline defines the modeled centerline L. Invalid coordinates, an invalid or zero-length line, and geometry processing errors produce an unknown edge. Reverse or identical coordinate sequences share one calculation and retain their original directed identities on output.

For radius r the true mathematical tube is `E = L ⊕ disk(r)`. A round GEOS buffer approximates circular portions with chords. Instead, Road Clock sweeps two fixed regular 32-sided kernels along every line segment. For a segment `[p,q]`, its sweep with a convex kernel K is `conv((p+K) ∪ (q+K))`. The engine unions these sweeps over the complete line. Inner circumradius is `max(0,r−10⁻⁷ m)`. Outer circumradius is `(r+10⁻⁷ m)/cos(π/32)`. In exact arithmetic the constructions satisfy `E_inner ⊆ E ⊆ E_outer`. The small radial padding covers rotation and translation round-off at regional metric scales. The zero-radius case uses the full line on both sides. The radius is independent of numerical tolerances. Road Clock applies no routing time margin.

## Coverage policy

Full coverage of the tube requires GEOS set containment of its outer envelope in the actual projected forecast footprint. The geographic guard is evaluated separately. To certify the entire tube, subdivide the projected centerline with maximum segment length 50 m. Disks about the subdivision vertices with radius `outer_radius + 25 m` cover the outer envelope. This follows from distance to the nearest subdivision endpoint on each segment. Inverse project the disk centers. Bound each disk's latitude change by angular distance `reach / 6,290,000 m`, and its longitude change by that bound divided by the cosine at the largest possible absolute latitude. Include a `10⁻⁹°` numerical pad. The effective radius floor is deliberately below the smallest WGS84 curvature radius multiplied by the regional UTM scale. The certificate applies within the local WGS84 UTM branch and at latitudes below 85 degrees. The longitude bounds also keep the entire certified tube inside the UTM zone and away from the antimeridian. A certificate needing over 16,384 samples is treated as unknown. This proves neighborhood coverage under the stated local projection assumptions, including the area between sample points. It is intentionally stricter than a vertex check. [PROJ UTM](https://proj.org/en/stable/operations/projections/utm.html) · [PROJ Transverse Mercator](https://proj.org/en/stable/operations/projections/tmerc.html)

Require a separate certificate against the declared road source bounds. The prototype requires that the entire exposure tube also fit those bounds. A forecast geographic guard other than the known regional check cannot certify a nonzero arrival result. The solver keeps the entire exposure and reports unknown when a certificate fails, even if a less conservative analysis might establish coverage. After verifying the road source, it can report zero if an actual witness lies in both the inner exposure and S₀ and the field reports zero there. Unknown portions cannot decrease a confirmed minimum of zero.

## Mathematical model and intervals

For M0 with isotropic speed R₀, `C=d(S₀,E)/R₀`. GEOS set distance accepts the complete seed and exposure shapes, including the interiors of road segments, seed holes and disconnected components. The outer-envelope distance provides a lower bound, with a distance allowance subtracted. The inner-envelope distance provides an upper bound, with the allowance added. Divide both by R₀. These bounds also apply to calm M1 when its rates reduce to isotropy.

For M1 put `a=(Rh+Rb)/2`, `c=(Rh−Rb)/2`, and let b be the transverse semi-axis growth rate. Use one local projected origin at the coverage centroid, then rotate to heading coordinates and scale the axes by `(1/a,1/b)`. In normalized space, the earliest contact with set E is the first t for which `d(Q(E),Q(S₀)+(c·t/a,0))−t ≤ 0`. This is equivalent to intersecting the translated radius-t disk enlargement of every normalized seed. Since `|c|/a<1`, that enlargement is nested. The distance term can increase by at most `|c/a|·Δt` under translation, so its difference from t decreases. This justifies bounded bisection.

Run bisection against the outer tube with the permissive predicate `gap ≤ ε` and retain the lower endpoint. Run it against the inner tube with the stricter predicate `gap < −ε` and retain the upper endpoint if established through H. A strictly positive outer gap beyond ε at H proves modeled absence through H. Otherwise, ambiguous contact through H remains unknown. The exact-horizon instant is inclusive when independently established. The typical bisection time tolerance is 0.001 s with at most 48 iterations. Bisection width controls the root search. The final interval also contains envelope and numerical effects, so it can exceed that tolerance.

The distance allowance is `max(10⁻⁸,128·machine_epsilon·coordinate_scale)` in the distance operation's units, with a further `128·machine_epsilon·H` allowance in the normalized M1 translation. The scale is the maximum absolute coordinate among the relevant geometries and one. These conservative engineering allowances are tested over supported regional inputs. They do not constitute a formal interval-arithmetic guarantee for arbitrary geometry or uncatalogued sources.

## Public statuses and WW-R07

| State | Rule |
| --- | --- |
| `already_affected` | Confirmed zero witness. Both private bounds and the public offset are zero. |
| `predicted_affected` | An upper bound is established through H and the lower bound floors to at least one second. Public arrival is reference time plus the floored lower bound. |
| `not_affected_within_horizon` | Full coverage and proof of absence through H. Both public arrival fields are null. |
| `unknown` | Incomplete or uncertain coverage, a straddled horizon, an unrepresentable positive subsecond lower bound, or an independent restriction. Both public arrival fields are null. |

Fractional bounds and the reason for an unknown result stay in the private record. A strict absence proof can retain H as a private lower bound with unknown upper bound. WW-R07 keeps precision until serialization and rounds positive public bounds down. A subsecond result stays unknown when the zero witness is unavailable. The public layer follows Manifest 1.0 and its existing GeoJSON schema.

## Burned-area policy

The Forecast result carries cutoff-eligible burned polygons separately from spread seeds. If the outer exposure envelope intersects a burned polygon, the result records a distinct private restriction and exposes public unknown. This includes uncertain contact in the outer envelope's small excess region. The restriction takes precedence over modeled arrival. It supplies no evidence about an active front, reopening, or clearance. Downstream routing must treat the edge as inadmissible unless supported by independent passability evidence. Recorded Road Clock source IDs include the actual fire forecast sources, the road source, and all burned-area sources used in this check.

## Persistence and Adaptive Routing handoff

The planner produces one record per directed edge. Before artifact validation, staging, or publication the repository checks the complete directed edge order against the validated snapshot graph. It checks finite nonnegative ordered bounds, status and public clock consistency, the reference time and horizon, buffer metadata, and cutoff-eligible attribution and timings. Initialization must retain its experimental or synthetic status. With burned evidence in the snapshot, it verifies the restriction against the outer exposure envelope before accepting the result.

During the planner stage the repository inserts the private `forecast_road_clock` row and registers its SHA-256 seal in one SQLite transaction. The seal binds the forecast ID, request, full graph and inputs in the snapshot, and private result. The result stores the clock, fractional bounds, reasons, restrictions, algorithm and buffer settings, source IDs, and initialization. Issued rows are insert-only. The normal artifact receipt and atomic activation transaction follow.

`ForecastRepository.load_road_clock(forecast_id)` returns the typed record and original directed graph only for a completed forecast without a recorded integrity failure, after verifying the seal and the stored result's semantics. Missing, unsealed, or invalid records cannot be used for routing. Startup and forecast status checks apply the existing integrity and fallback process when an expected private record is missing or its seal fails. Older unsealed forecasts remain viewable if their public receipt verifies. Run a new forecast to obtain a sealed private record for one of those cases.

Reload requires neither the scenario catalog nor a reconstructed field. For future routing, keep the forecast ID pinned to the original directed graph, enforce burned restrictions and unknown states, retain initialization labels, and apply any temporal margin separately. The continuous field remains in memory during computation. Visualization frames cannot reconstruct it.

## Verification and measured performance

RC01–RC24 cover segment interiors, full tube envelopes, an independent oblique analytical reference, head and back directions, holes, initial intersection and tangency, horizon limits, coverage, burned restrictions, rounding, reverse edges, invalid parameters, actual publication and private restart recovery. WW-R16 cases cover rejected planner output, damaged or missing private rows, changes to graph traversal data, fallback after restart, and a legacy database without a seal. The real `scenario_demo_01` request at 3600 seconds completed through Nginx. Manifest 1.0 and both hazard and Road Clock GeoJSON layers were served. The incident pointed to the completed ID. Three directed edges were published, with one predicted exposure and two modeled absences through the horizon. A separately tested failed replacement preserved the previous active forecast. Missing-engine behavior is verified by explicit dependency injection.

Run `python -m scripts.benchmark_road_clock --output ../docs/ROAD_CLOCK_BENCHMARK.json` from the backend. The 108 analytical cases cover three rate sets, three headings, four road normals and three radii. Expected values are calculated from infinite-line support and long segments containing that contact. On the recorded Windows host, maximum absolute lower-bound error was 0.1942 s, maximum upper-bound error was 0.2836 s, maximum late lower-bound error was 0 s, and mean/max interval width was 0.0516/0.3593 s. That control ran in 0.43 s with zero unknown cases.

The full road planner analyzed 10,000 directed synthetic edges (5,000 unique reversed pairs) in 17.88 s on the same host. There were 6,152 predicted, 3,836 after-horizon, eight already affected, and four unknown because the positive lower bound was less than one second. Mean/max width among finite intervals was 0.2982/0.5090 s. This measures planning after the continuous forecast has been computed. The 10,000-edge workload measures scalability and status distribution. Its geometry has no independent real-world truth. [Complete numerical report](ROAD_CLOCK_BENCHMARK.json)

The WW-03-R1 Linux run reproduced the numerical Road Clock metrics and status counts. The 108 analytical controls ran in 0.28 s and the 10,000-edge workload took 18.83 s. The six Forecast controls had a largest analytical error of `7.33×10⁻¹⁰ s` against the original `10⁻⁶ s` tolerance. [Forecast benchmark](FORECAST_ENGINE.md#verification-and-benchmark)

All outputs remain experimental or synthetic. Historical EMSR435 readiness and empirical wildfire validation remain pending. This implementation does not calculate routes, reopening, or operational safety. [Forecast Engine limits](FORECAST_ENGINE.md#comparison-with-minimum-travel-time-approaches-and-limits)
