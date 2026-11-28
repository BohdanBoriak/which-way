# WW-FE-08 frontend release acceptance

Target candidate `v0.1.0`. Initial branch `frontend/ww-fe-06` was clean at `7a946ae240898de2c03d72a5eb256da13e2826b2`. Local and GitHub `main` were `9dfda45d83430395dc73ac67ddd46ca1f9c4ab19`, an ancestor of the frontend branch. GitHub [PR #8](https://github.com/BohdanBoriak/which-way/pull/8) was open with those head and base revisions.

## Baseline and fixes

| Status | Check | Observed result |
| --- | --- | --- |
| PASS | Pristine frontend baseline under Docker Node 24.22.3 | `npm ci`, typecheck, **67 tests**, production build and production-only npm audit. The production audit reported zero vulnerabilities. Full install reported five moderate findings in development dependencies. |
| FAIL | Operator accepted a stale same-ID forecast at baseline | A refresh returned before fetching the published status and artifacts when the forecast ID matched. It now revalidates the incident state, public job, manifest and layers and rechecks the active pointer after loading. A failed check clears the forecast, mapped route, Road Clock and deadlines. Retry can load a healthy fallback. |
| FAIL | Galileo handoff was available before a bound round trip | Handoff now requires a valid demonstration decode of the same payload at the same reference time. Verify onset and duration band, allow quantized geometry, and withdraw confirmation on payload edits, context changes and failure. The ordinary Incident link remains separate. |
| FAIL | Adaptive route could disagree with published destinations | Citizen and Operator now use one policy for scenario eligibility and match against one destination in the pinned forecast. Destination identity, source, provenance, verification status, name and position must agree. Unavailable responses and baseline diagnostics cannot provide geometry. |
| FAIL | Observation features could cite an unrelated source | The loader checks that an observation's source exists in the manifest, is declared by its layer and agrees with feature provenance. Duplicate source IDs are rejected. |
| FAIL | Operator brand implied an agency affiliation | The heading is now `WHICH WAY / Operator`. The footer retains official guidance and experimental status. |
| PASS | Existing FE-R01–FE-R06 workflows | Audited forecast submission and polling, incident and publication revalidation, response and destination validation, fresh position and departure for current-scenario requests, locked route frames and Road Clock offsets, and model playback under advanced options. Current-scenario GPS uses a stub in regression tests. The release fixture uses synthetic starts. |

Regression tests cover same-ID refresh and failure, identity errors and active pointer races, verified and unrelated CAMF decode, loss of handoff on failure and edits, clipboard output, wrong or unverified route destinations, inappropriate geometry, signed and absent comparison margins, blocker fields, duplicate layer IDs and observation attribution. Existing tests retain coverage of deadline schema, nullable timestamps, duplicate nodes, the inclusive deadline second, stale requests, reconnects and the deterministic Action Engine.

## Reproduction

Run frontend commands on a Node version accepted by `frontend/package.json` (Node 24.22.3 was used for the baseline and release checks).

~~~sh
cd frontend
npm ci
npm run typecheck
npm test
npm run build
npm audit --omit=dev
~~~

For backend verification, install the project's test extra from `backend/` using the lock file and run pytest there. Run the contract checker and diff checks from the repository root.

~~~sh
cd backend
python -m pip install -c requirements.lock '.[test]'
python -m pytest
cd ..
python contracts/check_contracts.py
git diff --check
git status --short --branch
~~~

Use [release Compose](DEPLOYMENT.md) with distinct project names, test credentials and loopback ports. Use `WHICH_WAY_EVACUATION_PREVIEW=1` and `WHICH_WAY_ROUTING_MARGIN_S=60` for preview. Repeat with preview disabled for 1.0. Both projects use independent volumes. Authenticate only the Operator context. Open the Citizen link from an incognito or separate browser context. The fixture is `scenario_demo_01`, `source_demo_01`, `observation_demo_01`, reference `2026-11-27T12:00:00Z`, horizon 3600 s, step 900 s, origin `[24.006, 49.01]` and destination `destination_demo_01`. The date is on the model clock. [Jury walkthrough](DEMO_SCRIPT.md)

## Real backend control results

| Status | Departure (UTC, 2026-11-27) | Result |
| --- | --- | --- |
| PASS | 12:00:00 | `route_found`, 1315 m and 132 s. Fastest, Static and Adaptive all return an admissible model route on this fixture. |
| PASS | 12:35:10 | `route_found`. Deadline Map for `demo_node_1` includes this latest departure second. |
| PASS | 12:35:11 | `no_route`, with Fastest `hazard_deadline` on `demo_edge_2_3`. The deadline widget shows the modeled boundary passed. |
| PASS | 13:00:01 | `insufficient_data`, after the forecast horizon. |

| Status | Check | Observed result |
| --- | --- | --- |
| PASS | Manifest 1.1 publication | API polling reached `completed`. Manifest and all five layers matched the forecast, incident and scenario. Feature counts were 1 observation, 4 hazard, 3 Road Clock, 1 destination and 3 deadline nodes. Operator exercised the Road Clock and deadline controls. |
| PASS | Galileo encode and decode | CAMF 1.2 demo response preserved the payload and reference in the decode request. The 1800 s input decoded to `under_6_hours` and the 1000 × 750 m ellipse decoded to 1021 × 755 m. Clipboard read-back matched the Citizen link in a secure localhost context. |
| PASS | Release proxy gate | Production build served by Nginx. Backend health responded via the proxy. Anonymous Operator, incident/forecast creation, both CAMF endpoints and opt-in route comparison received 401. Private SQLite and staging paths received 404. Standard Citizen routing and advertised preview artifacts were public. |
| PASS | Anonymous Citizen entry | New browser context resolved the exact incident and requested the standard live route. Training label visible. No GPS request in the synthetic flow. |
| PASS | Manifest 1.0 compatibility | A separate release project published four layers. Operator showed that departure deadlines were unavailable and still rendered the standard Adaptive result. Citizen routed against the matching live incident. |
| PASS | Same-ID integrity failure and retry | Changed one Road Clock artifact in an isolated test volume. The backend reported a failed publication. Operator withdrew the forecast and its route tools, showed an error and loaded the verified prior forecast on retry. |
| PASS | Forecast replacement | Citizen and Operator switched to a new completed forecast for the same incident. Unit tests additionally cover a route response arriving late for the superseded forecast. |

## Browser and accessibility acceptance

Chromium 158.0.8127.88, production bundle, loopback release endpoints. Browser automation measured document width, verified that the primary controls could be scrolled into view and were hit-testable, and exercised focus and keyboard navigation. Incident creation moved focus to the incident heading. Separate contexts checked operator authentication and anonymous Citizen access.

| Status | Viewport | Observed result |
| --- | --- | --- |
| PASS | 360 × 800 | Operator and Citizen primary controls reachable, no horizontal page overflow. |
| PASS | 390 × 844 | Operator and Citizen primary controls reachable, no horizontal page overflow. |
| PASS | 768 × 1024 | Operator and Citizen primary controls reachable, no horizontal page overflow. |
| PASS | 1366 × 768 | Operator and Citizen primary controls reachable, no horizontal page overflow. |
| PASS | 1920 × 1080 | Operator and Citizen primary controls reachable, no horizontal page overflow. |
| PASS | Calm Mode and unavailable responses | Show route guidance reached the next-action state. Emergency help displayed a practice flow without a telephone link. Model departures produced readable no-route and insufficient-data states and returned to route guidance after restoring the reference time. |
| PASS | Connectivity and map resilience | Going offline withdrew verified route guidance. Reconnection recalculated against the confirmed forecast. With WebGL disabled the explicit map error and route text were available together. |
| PASS | Map overlays | At 390 × 844 the MapLibre canvas, driving route and hazard layer legend rendered against the live forecast. The orientation control was unobstructed. |
| NOT RUN | Live current-scenario GPS and device/browser matrix | The current-scenario geolocation policy was tested with deterministic browser-API stubs. Physical GPS, smartphone hardware, Safari, Firefox and a full accessibility audit were outside this run. |

## Final verification and release gates

| Status | Check | Result |
| --- | --- | --- |
| PASS | Frontend | On Docker Node 24.22.3, `npm ci`, typecheck, **78 tests**, production build and production-only audit. Production audit found zero vulnerabilities. The Vite build retains its existing large MapLibre chunk warning. |
| PASS | Backend | **479 Linux tests** ran against the current source. |
| PASS | Contracts | 20 HTTP fixtures across 12 operations and two artifact bundles for Manifest 1.0 and 1.1. |
| PASS | Release Compose | Two isolated projects with separate volumes and ports 18161/18162, production image builds and healthy services. Used disposable operator credentials. |
| PASS | Repository diff | `git diff --check` passed. |
| NOT RUN | External deployment and TLS on the public endpoint | Public infrastructure was outside this local acceptance. |
| BLOCKED | Final release | Independent final review and coordinated integration of PR #8 remain release gates. |

The prototype remains experimental. All live browser evidence here is for a synthetic wildfire and pinned model clock. CAMF validation was local. Routing provides driving decision support within forecast coverage and graph origin limits. Physical fire prediction, operational evacuation recommendations and turn-by-turn navigation are outside this acceptance.
