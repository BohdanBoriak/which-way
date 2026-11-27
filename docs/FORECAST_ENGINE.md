# Forecast Engine

## Scope and purpose

WHICH WAY is an experimental decision-support prototype. WW-02.2 provides a continuous analytical wildfire arrival-time field and derives cumulative map frames from that field. The isotropic M0 is a control and the anisotropic M1 is the synthetic demonstration default. Both share seeds, coordinates, coverage and horizon. Operational fire spread, incident association for separate fires in one acquisition, and route decisions need independent evidence and validation.

## Scientific background

- Rothermel (1972) derives a fuel-bed surface spread model and relates spread to fuel, moisture, wind and slope. Its predicted rates require inputs that this engine does not have. [USDA Forest Service INT-RP-115](https://research.fs.usda.gov/treesearch/32533)
- Anderson (1983) analyzes wind-tunnel evidence and discusses a double-ellipse description of shape. Richards (1990) develops an elliptical wave-front growth model. Here these are scientific context for directional growth. The constant translating ellipse below and its parameters are this implementation's stated experimental assumptions. [Anderson primary report](https://www.frames.gov/documents/behaveplus/publications/Anderson_1983_INT-RP-305_ocr.pdf) · [Richards DOI](https://doi.org/10.1002/nme.1620300606)
- Finney's FARSITE report develops perimeter expansion with multiple component models. His 2002 article describes minimum-travel-time paths on a landscape network and interpolation of arrival times. The publisher full text was inaccessible during this work. The author's published abstract was reviewed for the network method. ELMFIRE's technical reference describes coupling directional spread rates to level-set evolution. [FARSITE report](https://research.fs.usda.gov/treesearch/4617) · [Finney article abstract](https://www.researchgate.net/publication/249534201_Fire_growth_using_minimum_travel_time_methods) · [ELMFIRE mathematical background](https://elmfire.io/tech_ref.html)

## Mathematical formulation

Let S₀ be the union of all cutoff-eligible spread seeds in the projected plane. T(q) is the minimum, over paths from S₀ to q, of the path integral `∫ ds/R(heading)`. In the homogeneous experiments, a convex rate set K contains the origin. Its gauge `g(d) = inf{t ≥ 0 : d ∈ tK}` is positively homogeneous and subadditive. The integral along any path bounds the gauge of its net displacement from below. A straight segment attains it, so `T(q) = min_{p∈S₀} g(q−p)` and `F(t) = {q : T(q) ≤ t}`. Coverage limits where the model reports a value. The homogeneous model has no physical barriers at those limits.

### M0 isotropic model

K is a disk of radius R₀ in metres per second. Hence `T(q) = dist(q,S₀)/R₀` and a seed point at metric distance d contributes `d/R₀`. GEOS Euclidean distance operates on the complete projected set. Interior seed points have T=0 and a point in a hole has positive time unless another seed covers it.

### M1 anisotropic model and derivation

In orthonormal coordinates along and across the model heading let `a=(Rh+Rb)/2`, `c=(Rh−Rb)/2`, and `b` be the growth rate of the transverse semi-axis. The front from a point at time t is `(x−ct)²/a² + y²/b² = t²`. Its head and backing distances are `Rh·t` and `Rb·t`. The transverse semi-axis starts at the moving center. The radial speed from the ignition at a right angle is `b√(1−(c/a)²)`.

Expanding the front equation gives `At²+2Bt−D=0` with `A=1−(c/a)²`, `B=cx/a²` and `D=x²/a²+y²/b²`. Use the positive root. Across a polygon exterior or hole, minimize over each boundary segment, including its endpoints. For a point outside S₀, the minimizing initial point must be on the boundary. For an infinite line through a segment and facing q with unit normal n, the first contact time is `n·(q−p)/h(n)`, where `h(n)=cnₓ+√((a nₓ)²+(b nᵧ)²)` is K's support in the heading frame. The support point is `(c,0)+(a²nₓ,b²nᵧ)/√((a nₓ)²+(b nᵧ)²)`. Subtract its time-scaled displacement from q and check whether the contact lies on the segment. When it does, the line minimum applies. Otherwise the convex one-dimensional restriction attains its minimum at an endpoint. The solver takes the minimum over all valid candidates, preserving disconnected components and holes.

## Numerical stability

Compute `A=(Rh/a)(Rb/a)` to avoid subtracting nearly equal numbers and use `hypot(B,√A·hypot(x/a,y/b))` for the discriminant root. For `B≥0`, rationalize to `D/(root+B)`, with an explicit zero case. For `B<0`, use `(root−B)/A`. Pure axial displacements use direct rate division. Opposing line support uses the conjugate and `a²−c²=Rh·Rb`, and the contact calculation also rationalizes its backing-axis abscissa. Rates lie in `[10⁻⁹,10³] m/s` and require `Rh≥Rb`. These are numerical bounds. Independent tests exercise a ratio of `10¹¹` and the analytical benchmark enforces an absolute time tolerance of `10⁻⁶ s`.

## Wind and parameterization

Wind is clockwise from true north and identifies where the wind comes from. Convert to the true downwind bearing via `(from+180) mod 360`. Project a 100 m WGS84 geodesic chord centered at the scenario midpoint and normalize the difference of its UTM endpoints. This angle is constant across the scenario and includes local meridian convergence. The model has no correction for variation in heading away from the midpoint.

The synthetic baseline rate is `0.5 m/s`. The synthetic-only default wind gain is `k=0.25 s/m` with `F=1+k·wind_speed_m_s`, `Rh=R₀F`, `Rb=R₀/F` and `b=R₀`. Those values were chosen for the demonstration. They have no physical calibration or fuel assignment. M0 uses the baseline regardless of wind. Calm M1 reduces to M0 for the same baseline. Internal immutable parameters can set an explicit baseline, non-calm directional rates and cell size. The accepted synthetic gain range is `0–10 s/m`. Observed M0 or calm M1 requires an explicit baseline, and non-calm observed M1 requires explicit directional rates. The latter remain an experimental hypothesis. With standard configuration observed winds do not produce experimentally guessed spread rates. M1 validates wind availability and matching valid time. Model rates stay distinct from wind speed.

## Coordinate transformations

Use the snapshot's projected UTM CRS with metre axes and PROJ geographic transforms configured with `always_xy=True`. The whole scenario must fit the selected zone's declared area and hemisphere. The engine densifies WGS84 seed and scenario edges to roughly 500 m projected chord spacing. All distance and spread computations use the resulting metric plane. The evaluated footprint is the densified projected scenario polygon intersected with the canonical WGS84 rectangle checked by inverse transformation, with a `10⁻¹⁰°` round-trip tolerance. Frames are clipped in metric coordinates, inverse-projected after metric segmentation, and clipped to canonical bounds for the public representation. Invalid topology fails.

On the benchmark's 516 geographic boundary samples, the largest dual-coordinate round-trip error was `1.43×10⁻¹⁴°`, the largest sampled boundary-to-chord distance was `4.34 mm`, and the largest meridional scale deviation from unity was `0.0400%`. These checks describe that AOI and are no uniform distortion bound. [pyproj Transformer documentation](https://pyproj4.github.io/pyproj/stable/api/transformer.html)

## Spatial representation, coverage and ArrivalField

Four extents remain distinct. Manifest 1.0 bounds and `ForecastResult.bounds` retain the scenario's WGS84 extent, which matches Detection's bounds. `SourceMetadata.coverage` is declared observation or input-source coverage. The evaluated footprint is the actual projected mask, with the inverse WGS84 check, exposed by the continuous field and its metadata. Observation completeness is unknown even inside a source box. WW-R05 addresses the representation and checks. It does not establish empirical coverage of a fire.

WW-R14 requires the M1 wind source to declare valid WGS84 bounds that contain the whole scenario, with coincident boundaries allowed. Missing, malformed, and incomplete bounds fail with `invalid_wind_coverage`. This rule includes calm M1 and leaves the requested scenario extent intact. Declared coverage is a necessary input condition. Spatial homogeneity remains an explicit model assumption. M0 does not use wind coverage.

`sample(x_m,y_m)` returns `ModeledArrival(offset_s)` when the finite offset lies from zero through H, `no_arrival_within_horizon` for an evaluated point with arrival after H, and `insufficient_data` outside coverage or for invalid coordinates. `sample_batch` uses seconds, positive infinity and NaN respectively. `arrival_seconds` preserves uncensored analytical times inside coverage, for benchmarking and model-based exposure bounds. The raw analytical field and mask are independent of the choice of frame resolution.

WW-R15 validates field construction, including future use with rehydrated data. Seeds must be nonempty and valid with finite coordinates. The supported types are Point, MultiPoint, Polygon, MultiPolygon and collections composed of those types. Coverage must be a nonempty valid Polygon or MultiPolygon with finite coordinates. Construction also requires a positive integer horizon, valid spread rates, and a finite two-component unit heading. Invalid geometry or horizon fails with `invalid_arrival_field`. Geometry is used as supplied.

## Temporal initialization and source limitations

WW-R11 has a typed classification. Synthetic experiments use the selected fixture as S₀ at the reference time, even if its synthetic timestamp is older. Observed initialization carries `experimental_historical_initialization` or `experimental_observed_initialization`. A missing or inconsistent seed, timing, provenance or cutoff proof returns typed `insufficient_initialization_evidence`. Successful results carry exact seed ages, acquisition times, availability, and lag. All represented cases keep `pre_reference_evolution_resolved` and `eligible_for_operational_decisions` false. Neither the wind at the cutoff nor later observations reconstruct the fire before the cutoff. No pre-reference reconstruction was validated.

WW-R06 keeps source limitations attributable, including the represented observations and actual M1 wind input. The science record and manifest limitations preserve the source IDs. M0 retains snapshot wind as context in private metadata, and its calculation and layer source IDs omit wind unless the same source is needed for another role. Terrain, land cover, fuels, slope, and dynamic moisture do not affect M0/M1. A valid burned footprint is separate observational evidence with no implications about active spread or road traversability.

## Forecast frame generation

The display grid is aligned to multiples of the configured square cell size in UTM. It defaults to 60 m, with admissible values from 1 m to 2,000 m subject to the resource budgets. The saved frame grid specifies origin, width, height and cell size. Evaluate the exact field at every cell center once. Center coverage is the model mask, and uncovered cells use NaN. At each offset `0, step, …, H`, dissolve cells whose centers meet `T≤t` and union with the polygonal seeds before clipping. This yields nested modeled cell sets for a fixed grid. Practical inverse-projection and polygonization are subject to finite numerical precision. At zero a polygon seed retains its area and holes. A point has zero area and appears in observations, with an empty hazard frame. An offset with no representable area likewise has no public polygon feature. Frontend can infer empty offsets from the manifest clock. Frames portray cumulative modeled arrival and may contain positions whose center-cell visualization differs from exact arrival.

For selected centers, the Lipschitz bound on raw point arrival inside a cell is `L·h/√2` with cell size h and `L=a/(min(a,b)·Rb)`. This uses a disk known to lie inside K. It applies to the analytical model, and display error may be early or late. A partially covered cell requires point or geometry coverage checks independently of its color.

## Computational complexity and limits

With V seed vertices and edges and N sample points, elliptical evaluation costs O(VN) and holds O(V+N) numeric state. M0 uses GEOS geometry distance and has no raster solver. The display scans N cells per frame, stores one float64 arrival grid, and unions horizontal runs with GEOS. The configured bounds are 65,536 grid cells, 8 million frame-by-cell checks, 20 million evaluation work units (cells times seed edge/vertex work), 4,096 projected seed vertices, and 200,000 vertices over all published frames. Time grids allow 289 offsets over at most 86,400 seconds. The projected regional side limit is 200 km. Over-budget requests fail with a typed error. The requested resolution remains fixed. The float64 arrival grid alone is at most 512 KiB, with additional temporary arrays and GEOS geometry allocations.

## Verification and benchmark

The F01–F38 groups cover metric controls, point and polygon extremal cases, independent ellipse feasibility, high asymmetry, true versus grid north, time/cutoff/provenance, frame nesting and holes, limits, and end-to-end publication with test-only Planner. The standard application returns `engine_unavailable` before publication while Planner is absent. Errors use stable typed codes and fixed messages.

All 49 new verification cases and 142 previous cases passed in Linux. Windows ran 190 cases successfully and skipped the symbolic-link check due to host privilege. The existing engine registration test was updated for the new default composition and still verifies the same public error and absence of published files.

WW-02.2-R1 adds 71 regression cases for wind coverage and field construction. All 262 cases passed in Linux. The six benchmark cases reproduced the baseline arrival, spatial, and projection metrics with the original numerical tolerance.

From `backend`, run `python -m scripts.benchmark_forecast --output ../docs/FORECAST_BENCHMARK.json`. The report preserves the six cases, model settings, PRNG seed, versions and timings. The reference uses equivalent normalized-circle distance feasibility and 64 bisection steps, independently of the production point quadratic and segment contacts. Spatial reference shapes use high-resolution normalized buffers at 210 and 420 s (256 segments per quadrant) and are also a numerical approximation. The benchmark compares raw analytical time and independently checks center time assigned to sample locations. It measures MAE, RMSE, maximum absolute and late error, late fraction, IoU, area error, wall time and Python-traced memory. GEOS native allocations are outside the Python memory measurement.

Across 6 × 1,024 samples, maximum absolute analytical error was `7.34×10⁻¹⁰ s` and all cases met the `10⁻⁶ s` criterion. Center approximation error was larger:

| Cell size | MAE across cases | Worst late error | IoU at 420 s |
| --- | --- | --- | --- |
| 40 m | 9.0–13.4 s | 46.2 s | 0.954–0.973 |
| 80 m | 18.1–27.0 s | 93.6 s | 0.917–0.949 |
| 160 m | 36.3–51.8 s | 182.0 s | 0.817–0.909 |

The finest grid used at most about 0.56 MB of Python-traced peak memory and 0.036 s for two metric display footprints on the recorded host. This excludes full application, API, and publication overhead. Complete per-case metrics and environment are in [the benchmark report](FORECAST_BENCHMARK.json). These controlled experiments measure numerical behavior under stated assumptions.

## Comparison with minimum-travel-time approaches and limits

The homogeneous gauge has a closed-form straight-segment optimum. Finney's network approach addresses heterogeneous spread in a discretized landscape, where a global straight segment generally ceases to minimize travel time. A future heterogeneous solver can implement the same status-aware ArrivalField with a different error model. Current limits include one wind epoch and heading, absence of source-specific uncertainty buffers, no fuel/slope calibration, and unknown fire state outside and before model coverage.

EMSR435 remains outside the catalog. Its UTC availability and cutoff-eligible wind remain unconfirmed and a burned polygon has a self-intersection. Empirical wildfire validation remains pending. [EMSR435 data checks](DETECTION_ENGINE.md#emsr435-historical-candidate)

## WW-R04 — Manifest 1.1 provenance proposal

Manifest 1.0 remains canonical. The current publisher selects the sources used by its layers and refuses publication with `forecast_source_provenance_unsupported` if any has modeled provenance. Approved 1.1 could replace its inherited `sources` reference with a 1.1 `oneOf` of the unchanged 1.0 observed/synthetic source and a new modeled source. The modeled entry would require `source_id`, `name`, `dataset_reference`, `provenance: "modeled"`, `model_run_time`, `valid_at` and `received_at` (UTC). Record `model_run_time≤received_at≤cutoff`. `valid_at` describes the physical target time, can follow receipt, and must match the modeled input's use time. Retrospective providers must document dissemination evidence and distinguish later downloads or reanalyses. Internal modeled sources would need explicit run and validity metadata to export the new representation.

After backend and frontend approval, update the canonical 1.1 source definition, packaged runtime copies and registry, contract checker and 1.1 examples. Add fixtures for availability before/after cutoff, distinct validity and run times, and rejection of the modeled entry by 1.0. Update frontend source types and display so a modeled source cannot appear as an observation. Keep published 1.0 bundles interpretable under their original schema.

## Road Clock handoff

Use the continuous `ArrivalField` as the mathematical source for Road Clock. Hazard frames approximate the model for visualization. Pin the forecast ID, initialization state, horizon and projected CRS. Verify that the entire road exposure buffer is inside the evaluated footprint and geographic guard, independently of the chosen time samples. Preserve insufficiency where any relevant part lacks evaluated data, and screen independent burned-area constraints separately.

For M0 the geometry minimum is GEOS set distance between the exposure geometry and S₀ divided by R₀. For M1, establish a δ-cover for the entire exposure. Every point in the buffer must be within a proven distance δ of a sample with a finite uncensored modeled time. Then `[max(0,min(T_samples)−Lδ), min(T_samples)]` brackets the minimum in exact arithmetic. When implementing this check, allow for floating-point error by using conservative upper bounds for L and δ and subtract a justified time tolerance before computing the lower endpoint. Round a lower bound down if the consumer requires whole seconds. Refine the cover or preserve uncertainty if the resulting interval straddles the horizon or a decision threshold.

All results from the current model are synthetic or experimental. Retain the initialization label and operational eligibility flag when deriving road exposure. Experimental historical initialization supplies no basis for an operationally reliable recommendation.

The worker writes a private, insert-only `forecast_science` record keyed by forecast ID before Planner. It contains model/version, extent, CRS, horizon, model configuration, observed wind context, source IDs, seed timings, cover polygon, grid and limitations. The existing input snapshot pins the seed and source geometries. The point/batch field itself is live within the pipeline in WW-02.2. When Road Clock adds reloadable field use, stage a private versioned representation of the projected seed union and evaluated mask (for example WKB with CRS and typed metadata), and record its checksum beside the immutable scientific metadata before public activation. Rehydrate from those private files, never from frames. Define restart reconciliation for that receipt using the existing publication pattern.

## Verified references

Primary sources reviewed for scientific context and the abstract for the network method. [Rothermel 1972](https://research.fs.usda.gov/treesearch/32533) · [Anderson 1983](https://www.frames.gov/documents/behaveplus/publications/Anderson_1983_INT-RP-305_ocr.pdf) · [Richards 1990](https://doi.org/10.1002/nme.1620300606) · [Finney 1998](https://research.fs.usda.gov/treesearch/4617) · [Finney 2002 DOI](https://doi.org/10.1139/x02-068) · [ELMFIRE](https://elmfire.io/tech_ref.html)
