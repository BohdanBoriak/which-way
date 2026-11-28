# WW-08 mathematical and integration validation

WHICH WAY is an experimental decision-support prototype. This report combines earlier controlled numerical evidence and new WW-08 measurements. The freeze covers application behavior, physical models, public contracts and frontend code. The new code is an isolated validation harness against baseline `f919b82e75003cfa4f95664aff14b7bd109e39a0`.

## Methods and evidence

| Component | Implemented method | Evidence in this report |
| --- | --- | --- |
| Forecast M0 | Homogeneous isotropic arrival from the projected seed set at constant speed | Archived independent analytical controls and frame approximation measurements |
| Forecast M1 | Homogeneous translating ellipse with directional rates, continuous arrival and minimum over point and polygon seeds | Archived independent normalized-circle feasibility controls. WW-08 sensitivity uses the unchanged M1 implementation. |
| Road Clock | First contact with the buffered directed road. M0 uses set distance and M1 brackets contact using inner and outer exposure envelopes and bisection. | Archived analytical line-contact controls, interval widths and large synthetic graph run. WW-08 records raw per-edge intervals for the sensitivity experiments. |
| Adaptive and baseline routing | Earliest-arrival search on positive, directed travel costs with strict hazard constraints. Fastest and Static candidates are replayed against the same constraints. | WW-08 measures all three strategies and checks their results with independent enumeration and replay. |
| Evacuation Deadline Map | Reverse latest-departure search with open and inclusive bounds, whole UTC seconds, and a second optimistic pass | WW-08 compares labels with independently enumerated paths and a whole-second oracle, then checks both sides of each supported boundary. |
| Local Galileo EWSS | CAMF Issue 1.2 Test profile with a 122-bit payload and strict Base64 transport | Earlier independently assembled bit vectors. WW-08 rechecks the live encode/decode path. |

The forecast and Road Clock benchmarks below are carried forward from prior iterations. Their outputs remain unchanged in this revision. The full benchmark workloads were not repeated. [Forecast benchmark](FORECAST_BENCHMARK.json) · [Road Clock benchmark](ROAD_CLOCK_BENCHMARK.json) · [CAMF validation](GALILEO_EWSS.md)

## Forecast numerical accuracy and discretization

Across six archived analytic cases with 1,024 samples each, maximum absolute error was `4.63×10⁻¹⁰ s` for M0 and `7.33×10⁻¹⁰ s` for M1. Every case met the `10⁻⁶ s` numerical tolerance. The benchmark reference solves arrival via normalized-circle distance feasibility with 64 bisection steps. Cases include calm, directional wind, point sets, and polygons with holes. The reference and engine use the same mathematical assumptions.

| Display cell size | Centre approximation MAE across cases | Worst late approximation | IoU with model reference at 420 s |
| ---: | ---: | ---: | ---: |
| 40 m | 9.0–13.4 s | 46.2 s | 0.954–0.973 |
| 80 m | 18.1–27.0 s | 93.6 s | 0.917–0.949 |
| 160 m | 36.3–51.8 s | 182.0 s | 0.817–0.909 |

The display estimates assign times at cell centres. IoU compares model footprints with high-resolution model-based reference shapes. Hazard and Road Clock decisions use the continuous field. The finest display grid used up to about 0.56 MB of Python-traced peak memory and 0.036 s for two footprints on the archived host. Those timings exclude API and publication work, and the memory figure excludes native GEOS allocations. [Forecast model and benchmark methodology](FORECAST_ENGINE.md#verification-and-benchmark)

Physical predictive accuracy has status **NOT VALIDATED**. The solver assumes homogeneous spread, a fixed reference-time seed set and a single wind epoch and grid heading. It has no calibrated fuels, terrain, moisture or changing weather inputs, and it cannot reconstruct pre-reference fire growth. Numerical agreement with the analytical reference establishes implementation accuracy under the model assumptions. It supplies no estimate of actual fire-arrival error.

## Road Clock numerical evidence

The archived 108 analytical line-contact cases covered three directional-rate sets, three headings, four normals and three buffer radii. Maximum absolute error was 0.1942 s for the lower bound and 0.2836 s for the upper bound. The largest late error of the lower bound was 0 s in those cases. Mean and maximum interval widths were 0.0516 s and 0.3593 s. There were zero unknown cases in this analytical control.

The earlier 10,000-directed-edge workload used 5,000 unique reversed pairs. It took 17.88 s on the recorded Windows host, or 559 directed edges/s, and 18.83 s in the prior Linux rerun. Finite intervals in the graph had mean width 0.2982 s and maximum width 0.5090 s. Four edges were unknown due to a positive subsecond bound that could not be represented by the public status. This graph benchmark begins after calculation of the continuous forecast and uses synthetic road geometry. Conservative lower bounds relative to this model do not establish road passability or physical safety. [Road Clock verification](ROAD_CLOCK.md#verification-and-measured-performance)

## WW-08 route control

The control uses four nodes, six directed edges, four simple paths from A to D, horizon 200 s, departure at offset zero and margin 60 s. Independent enumeration excludes the one-second burned shortcut from all strategies. The replay counts edge-constraint violations and calculates the raw margin `C − exit` before subtracting the configured margin. Timings are the median of five batches of 200 executions per strategy, divided by 200. Each timing includes transition preparation, path search and replay, without HTTP, storage or forecast calculation.

| Strategy | Candidate | Duration | Violations | Minimum raw margin | First blocker | Median compute |
| --- | --- | ---: | ---: | ---: | --- | ---: |
| Fastest | A → D | 5.00 s | 1 | −5.00 s | Already affected edge `direct` | 0.076 ms |
| Static | A → B → D | 20.00 s | 1 | 60.00 s | `bd` exits at 20 s. Its buffered exit equals the 80 s hazard bound. | 0.114 ms |
| Adaptive | A → C → D | 30.75 s | 0 | 69.75 s | None | 0.173 ms |

The strict predicate rejects equality. In this synthetic example the shorter analytical candidates are rejected and the longer adaptive path satisfies the modeled constraints. These small-graph timings were measured with Python 3.12.4 on Windows AMD64 and do not establish production latency. [WW-08 raw measurements](WW08_EXPERIMENT_RESULTS.json)

## WW-08 deadline validation

Seven fixed four-node controls yielded 28 node outcomes. The independent oracle enumerated all simple directed paths and feasible UTC seconds through the horizon. It checked modeled bounds by exact rational replay and kept an optimistic case for unknown coverage. The reverse engine agreed on all 28 results, with 13 `deadline_known`, 13 `no_route`, and two `insufficient_data`.

- The last supported second was feasible in all 13 labeled cases, with six positive-length forward routes and seven separately verified zero-edge arrivals at eligible destination nodes.
- The following second had no confirmed route for all 13. The forward or zero-trip check yielded four `no_route` and nine `insufficient_data`, including horizon and destination limits. The public route API intentionally supplies insufficient data for requests already at their destination because it has no driving geometry or assessment of conditions at the site.
- The strict fractional-edge control gave seconds 9 and 12 at upstream nodes. An equal-time inclusive path to a second destination preserved second 10. With a fractional reference, rounding used the absolute UTC clock.
- An unknown shortcut moved the optimistic last second from 23 to 29 and made the outcome unresolved. A different shortcut changed the continuous bound within the same second and left the published second 4 supported. Burned and private-access edges stayed excluded, and the isolated eligible destination remained unresolved.

Deadlines are operator planning evidence. UX must avoid any instruction to wait until the displayed time. [Deadline methodology](EVACUATION_DEADLINES.md) · [Node-by-node oracle output and boundary checks](WW08_EXPERIMENT_RESULTS.json)

## WW-08 one-factor sensitivity

The 11 experiments use the same synthetic `scenario_demo_01` M1 ignition, road geometry and wind speed of 3 m/s, horizon 3600 s, frame interval 900 s, and route from `demo_node_1` to `demo_node_3` departing 2100 s after `2026-11-27T12:00:00Z`. The baseline uses base spread rate 0.5 m/s, wind from 270°, 30 m outward Road Clock radius, 60 s routing margin and 10 m/s driving speed. Radius describes each side of the road centreline. Each other run changes one listed setting. Driving speed changes travel duration while retaining all geometry, costs in metres and access attributes.

| Changed setting | Contact interval on `demo_edge_2_3`, s | Route status | Exact duration, s | Minimum raw margin, s | Latest departure at node 1, s |
| --- | ---: | --- | ---: | ---: | ---: |
| Baseline | [2301.510, 2301.856] | `route_found` | 131.5 | 70.010 | 2110 |
| Spread rate 0.4 m/s | [2876.888, 2877.320] | `route_found` | 131.5 | 645.388 | 2685 |
| Spread rate 0.6 m/s | [1917.925, 1918.214] | `no_route` | — | — | 1726 |
| Wind from 0° | [1285.281, 1285.454] | `no_route` | — | — | 1093 |
| Wind from 180° | No modeled contact through 3600 | `route_found` | 131.5 | — | 3468 |
| Radius 15 m | [2337.327, 2337.500] | `route_found` | 131.5 | 105.827 | 2145 |
| Radius 60 m | [2230.290, 2230.974] | `no_route` | — | — | 2038 |
| Margin 30 s | [2301.510, 2301.856] | `route_found` | 131.5 | 70.010 | 2140 |
| Margin 120 s | [2301.510, 2301.856] | `no_route` | — | — | 2050 |
| Driving speed 5 m/s | [2301.510, 2301.856] | `no_route` | — | — | 1978 |
| Driving speed 15 m/s | [2301.510, 2301.856] | `route_found` | 87.667 | 113.844 | 2153 |

All 33 directed-edge statuses and raw bounds are in the result file. The two directions of the first segment had modeled contact at [2001.980, 2002.157] s when wind was from 0°. They had certified absence of modeled contact through the horizon in the other 10 runs. An absent finite contact is censored by the horizon. A raw margin is undefined on a supported path with no finite hazard contact, and duration and margin are omitted when there is no supported route for the specified departure.

The one-factor ranges show model behavior on this fixture. Changing routing margin or driving speed leaves edge contacts unchanged. Increasing the radius from 30 m to 60 m moved the conservative contact on `demo_edge_2_3` earlier by 71.221 s and changed the route outcome at the selected departure. The cases do not establish an optimal field margin, practical speed, causation in a real incident or sensitivity over other geometries. The baseline isolated elapsed stages were 57.10 ms Forecast, 12.25 ms Road Clock, 0.24 ms route search and 0.29 ms deadlines. Per-run timings are diagnostics from this host. [Full sensitivity inputs, per-edge intervals and timings](WW08_EXPERIMENT_RESULTS.json)

## EMSR435 historical readiness

**NOT VALIDATED.** The read-only WW-08 audit verified the existing 7,022,025-byte pinned Monit03 archive against its SHA-256 and reproduced the prepared source metadata and observations. The source is observed Copernicus EMS from SPOT7 at `2020-04-23T09:04:00Z`. The activation lists delivery as `2020-04-23 18:53:07` without an explicit timezone. The local source has null `available_at`, and all 15 observations lack verified receive time. A retrospective cutoff cannot be derived responsibly from that field. [Copernicus activation](https://mapping.emergency.copernicus.eu/activations/EMSR435/) · [Monit03 map](https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR435/EMSR435_AOI01_DEL_MONIT03_r1_RTP01_v1.pdf)

The local bundle has eight active-flame points and seven separate cumulative burned-area records. GEOS found a ring self-intersection in `emsr435_burned_1`. The prepared roads and land-use files are present. The catalog has no validated `scenario.json` and no verified cutoff-eligible wind covering the area. Later monitoring products are listed publicly, but the prepared bundle has no independent held-out observation matched to a forecast verification time. The Monit03 cumulative burned area is unsuitable as independent truth for a forecast initialized from that input. The historical forecast, its IoU and fire-arrival error were not run or estimated. [Historical preparation](GEODATA.md) · [Observation interpretation and known limitations](DETECTION_ENGINE.md#emsr435-historical-candidate)

## Docker/Nginx integration

One smoke run used a disposable Compose project with a new private and public volume. The default 1.0 forecast completed first. After enabling preview on the same isolated deployment, a new forecast ID published 1.1. The original bundle remained readable with the same content. Manifest 1.1 advertised all five layers, with 1 observation, 4 hazard frames, 3 directed Road Clock features, 1 destination and 3 deadline points.

| Check | Observed result |
| --- | --- |
| Incident, forecast and publication | HTTP 201 and 202, then `completed`. The incident pointed to the completed forecast. All five advertised preview layers were readable. |
| Adaptive and Explainable Routing | At reference time the route was 1315 m with a public duration of 132 s. All three strategies found the same admissible route at that departure. The base shape had no explanation and the opt-in query added it. |
| Deadline boundary | Node 1 accepted `12:35:10Z` and rejected `12:35:11Z` with `no_route` and blocker `hazard_deadline` on `demo_edge_2_3`. Nodes 2 and 3 reported `12:35:55Z` and `12:37:21Z`. |
| Unavailable and conflicting requests | A departure after the forecast horizon returned `insufficient_data` without geometry. An incident/forecast mismatch returned HTTP 409 and `forecast_incident_mismatch`. |
| Missing and corrupted published artifacts | Each isolated replacement reported `artifact_integrity_error`. Routing refused the affected forecast and returned `insufficient_data`. In both cases the incident reverted to the previously verified preview forecast. |
| Local CAMF | Encode and decode returned 200 and the decoded band was `under_6_hours`. An invalid transport payload returned 422 and `invalid_camf`. |
| Citizen link | HTTP 200 served the SPA entry for `/citizen?incident_id=…`. The current view has no incident lookup or rendered guidance from this query. |
| Backend restart | The same active forecast, both manifest versions, every artifact and the opt-in route response were returned after restart. |
| Automated validation | 479 backend tests passed on Linux in 97.71 s. Contract checker passed 20 HTTP fixtures across 12 operations and two artifact bundles. `git diff --check` passed. |

The backend is ready for the local synthetic demonstration in the validated two-container configuration. The run establishes neither full citizen UX integration nor an operational deployment. [Recorded smoke results](WW08_INTEGRATION_RESULTS.json) · [Frontend integration handoff](FRONTEND_HANDOFF.md)

## UX validation handoff

**NOT RUN.** Use the same synthetic incident evidence and controls in the map-first view and Calm Mode. Recruit six to ten consenting participants for a formative comparison after both views consume the same backend states. Counterbalance the interface order and rotate two equivalent fixture variants to reduce learning effects. Use consistent assistance rules and a fixed 120-second limit per task. Record anonymous study IDs and events without real locations or incident data.

Use two scripted tasks. In the first, the user receives an available route and should select the displayed current driving action. In the second, the forecast changes and the route becomes unavailable. A correct action is to use the authority/help path or acknowledge the updated unavailable state as defined by the task script. Agree on the correct action and a list of errors before recording the first participant. Try keyboard-only navigation and a run with unavailable map tiles as separate accessibility checks.

| Metric | Definition |
| --- | --- |
| Time to first correct action | Seconds from the rendered starting state to the first scripted action. Record timeout separately. |
| Erroneous actions | Count of scripted mistakes, including trying to follow a stale route or selecting an action that contradicts the unavailable state. |
| Interactions | Clicks, taps and keyboard activations between start and resolution or timeout. |
| Scenario success | Correct task resolution without a facilitator prompt within 120 seconds. |
| Subjective clarity | Immediately ask how clear the next action was on the same 1–5 scale, followed by one open question about confusion. |

Report per-condition medians and ranges, paired participant differences, success denominators and qualitative failure themes. Treat a small formative sample as directional design evidence. Keep map-first and Calm Mode data separate. No current claim is made about which interface performs better.

## Findings and limits

| Priority | Finding | Effect |
| --- | --- | --- |
| P0 product dependency | Citizen view has no `incident_id` query consumer or route and alert rendering for this flow. Calm Mode and the matched comparison views still need frontend integration. | A live API demo can open the SPA, but full citizen task completion and participant validation remain pending. |
| P1 data defect | `emsr435_burned_1` contains a ring self-intersection. | The prepared historical data cannot pass the current geometry validator. An upstream disposition is required before a historical run. |
| P1 evidence gap | EMSR435 UTC availability, cutoff-eligible wind coverage and a matched held-out observation remain unverified. | Physical wildfire accuracy and time-to-contact error remain unmeasured. |

The executed P0 backend controls and smoke checks did not expose a blocking backend defect. Exact graph-node attachment, fixed speeds, the experimental 60 s margin, monotone closures and synthetic or uncalibrated hazard assumptions remain limits. Public artifact integrity is checked by forecast status and route evaluation. The smoke verifies refusal and fallback after those checks. Cached static responses have their own expiration window.

## Reproduction

Run from `backend` with the project Python 3.12 environment. The inputs are the built-in demo and fixed four-node controls. Run the historical audit only against already prepared private files. It performs no downloads or writes. The smoke starts a uniquely named local Compose project, modifies two artifacts belonging to its own disposable forecasts, and cleans up that project's volumes.

```sh
python -m scripts.validate_mvp --output ../docs/WW08_EXPERIMENT_RESULTS.json
python -m scripts.audit_emsr435
python -m scripts.smoke_mvp --output ../docs/WW08_INTEGRATION_RESULTS.json
```

The smoke uses loopback ports 18141 and 18142 by default. Supply `--backend-port` and `--frontend-port` to select unused local ports. Stage timings vary by host and runtime load. A second run of the WW-08 mathematical harness reproduced every recorded non-timing value exactly on the same host.

Run from the repository root to reproduce the Linux suite and contract checks. Use the test dependencies from `backend/requirements.lock` and the contract checker environment described in the repository.

```sh
docker build -t which-way-ww08-backend ./backend
docker run --rm --user 0 --mount "type=bind,source=$PWD,target=/source,readonly" \
  --workdir /source/backend which-way-ww08-backend sh -ec \
  'python -m pip install -q -c requirements.lock httpx2 pytest pyyaml &&
   PYTHONDONTWRITEBYTECODE=1 python -m pytest -p no:cacheprovider -q'
python contracts/check_contracts.py
git diff --check
```
