# v0.1.0 demonstration acceptance

WW-11 starts at `08e13d31c86b8ef8044f87475ec3d3f5e0d9463b`, after the integrated frontend. Historical WW-09 infrastructure and WW-FE-08 browser evidence are summarized below. WW-11 adds independent local automation checks and a production handoff. [Browser acceptance](FRONTEND_RELEASE_ACCEPTANCE.md) · [CI/CD handoff](CI_CD.md)

| Status | Check | Evidence / remaining work |
| --- | --- | --- |
| PASS | Release Compose configuration, Docker build and startup | Built backend and base Vue/Nginx images. Both health checks passed. Smoke verifies loopback only, absent backend host binding, read-only public artifacts, private volume isolation, restart policy and log rotation. |
| PASS | Backend suite and contracts | 479 Linux backend tests passed. Contract checker validated 20 HTTP cases across 12 operations and two artifact fixtures for Manifest 1.0 and 1.1. |
| PASS | Operator and public HTTP access | Proxy challenges Operator UI and mutation routes including forecast/alert operations. Query-based route comparison requires credentials. Ordinary Citizen route access works without credentials. |
| PASS | Local network and data protections | Tested 64 KiB limit (413), burst limit (429), private and SQLite paths, staging, directory access, unlisted files and symlinks. A synthetic route-request marker was absent from persisted data. Secret-pattern and credential-marker scan covered 11 files in the base frontend bundle. |
| PASS | Synthetic backend forecast and routing | Created an incident, completed the forecast, fetched Manifest 1.0 and all four layers including Road Clock/hazard frames. Adaptive returned 132 s at the fixed model reference, `no_route` following the deadline, and `insufficient_data` outside the horizon. |
| PASS | Galileo EWSS endpoint round trip | Local CAMF encode and decode returned a demonstration-only result. |
| PASS | Linked Citizen HTTP entry | `/citizen?incident_id=...` served the Vue shell. Incident lookup and guidance rendering require frontend acceptance. |
| PASS | HTTPS proxy configuration syntax | `nginx -t` passed in a local Nginx container using a temporary self-signed certificate. |
| PASS | Restart, update and backup/rollback | Isolated Compose projects retained the incident and forecast through restart and a label-only image update. The smoke rejected a damaged checkpoint, reloaded both archived images by their original IDs, and restored SQLite, the original bundle and route. An incident created after the checkpoint stayed outside the restored project. |
| PASS | Integrated frontend Docker build, tests and asset scan | The local release smoke serves the production bundle. WW-FE-08 ran the integrated browser workflow. |
| PASS | Operator acceptance | WW-FE-08 exercised creation, forecasts, Road Clock and the local EWSS UI on the synthetic model clock. |
| PASS | Manifest 1.1, Deadline Map and route comparisons in release | WW-11's release smoke reopened the original 1.0 bundle and read all five layers of the 1.1 preview. The preview comparison is operator-only. |
| PASS | Citizen acceptance and Calm Mode | WW-FE-08 exercised the linked incident, modeled time, Adaptive Routing, Calm Mode and both unavailable outcomes. |
| NOT RUN | External computer and smartphone via HTTPS | Requires approved external host/endpoint, DNS and valid TLS. Verify the complete flow after deployment. |
| BLOCKED | Final tag or GitHub Release | Requires independent review and a separate owner decision. |

Run the local release smoke with `python -m deploy.release_smoke` from the repository root with Docker available. Optional `--port` and `--restore-port` select free loopback ports. It builds from the checkout, uses disposable synthetic state and stops its test stacks. It retains their volumes. Use the [jury script](DEMO_SCRIPT.md) for post-integration acceptance and record the tested commit, browser/device, forecast ID and observed status. The prototype is experimental. Historical validation and user-study outcomes are pending.

## WW-11 automation verification

| Status | Check | Evidence or dependency |
| --- | --- | --- |
| PASS | Workflow and entry-point syntax | `actionlint` 1.7.11, `bash -n` and Python compilation passed. A malformed forced-command input exited 2 before sudo. |
| PASS | Backend and contracts | 479 Linux tests passed. Contract checker passed 20 HTTP fixtures across 12 operations and two artifact bundles. |
| PASS | Frontend | Supported Node 24 ran `npm ci`, typecheck, 78 tests, build and production-only audit. The production audit reported zero vulnerabilities. |
| PASS | Restricted source contexts | `python -m deploy.permissions_smoke` built both images from `0700` directories and `0600` files. Backend health responded as `10001:10001` with root-owned, non-writable application code. The Nginx user read frontend assets. |
| PASS | Isolated release Compose | `python -m deploy.release_smoke` exercised both manifest versions, production Nginx, Basic Auth, anonymous Citizen entry, preview comparison, data guards and checkpoint restore. |
| PASS | Deployment transaction and rollback | `python -m deploy.deployment_smoke` rejected unapproved compatibility before downtime. It then rejected a healthy candidate with `/api/scenarios` returning 503, restored both previous image IDs and verified the original forecast and resource caps. A subsequent successful activation and manual rollback preserved a newly created incident. The external probes used loopback fixtures. |
| PASS | Git diff | `git diff --check` passed. |
| NOT RUN | GitHub-hosted CI and release | Workflow definitions were checked locally. No workflow dispatch or registry publication was performed. |
| NOT RUN | Production SSH, GHCR and HTTPS | No VPS provisioning, digest pulls, deployment, or live WHICH WAY or UGV probes were performed. The existing UGV probe URL must be confirmed by the administrator. |
| BLOCKED | Automated production activation | Independent review, protected `main`, Environment and host configuration, baseline registration, exact-pair compatibility approval, registry access and the first manual release remain required. Keep `ENABLE_AUTO_DEPLOY=false` through that release. [Provisioning and migration](CI_CD.md) |

## WW-11-R1 private bootstrap verification

R1 starts from `f8a4e6b7d273a3a6041106d98f81e9bb13f93dc9`.

| Status | Check | Evidence or dependency |
| --- | --- | --- |
| PASS | Private Git and release binding regressions | Nine offline Linux tests exercised the constructed Git subprocess arguments, first-parent gating, rejection of missing or insecure SSH files, dispatch mode and the exact summary-to-SSH digest pair. A different successful attempt cannot replace the reviewed pair. Git network access was mocked. |
| PASS | Publish-only production exclusion | GitHub's expression evaluator ran 15 offline gate and structure assertions against the workflow. Publish-only excludes `production`. Manual deployment requires the verified record and the automatic path requires a successful publish. The hosted scheduler was not exercised. |
| PASS | Release workflow syntax | `actionlint` validated the workflow, and `bash -n` validated the forced-command wrapper. |
| PASS | Restricted Docker source modes | The local build with 0700 directories and 0600 files started backend as `10001:10001`. Nginx could read the built frontend assets. |
| PASS | Release and rollback smoke | The isolated Nginx deployment served Manifest 1.0 and 1.1. The 503 case restored both prior image IDs and the original forecast. A compatible manual rollback retained a newly created incident. |
| PASS | Existing CI checks | 479 Linux backend tests, 78 Node 24 frontend tests, the contract checker, the production build and production npm audit passed. |
| PASS | Repository diff | `git diff --check` passed. |
| NOT RUN | Live GitHub, GHCR and VPS acceptance | Hosted dispatch, private Git key access, registry publication, VPS digest pulls and production deployment require operator execution after review. |
| BLOCKED | First production activation | Run the private Git preflight and staged GHCR bootstrap before enabling automation. [First-release sequence](CI_CD.md#github-configuration-and-ghcr-migration) |

## WW-11-R2 hosted CI fixes

The first hosted run completed backend pytest and the frontend job. The backend contract step reported a missing `openapi_spec_validator`. The release smoke hit permission errors when the unprivileged runner opened and tried to remove a root-owned checkpoint directory. [Hosted run](https://github.com/BohdanBoriak/which-way/actions/runs/46157279274)

Local verification used a disposable Ubuntu WSL checkout on ext4, running as UID 1000 with Docker access. A direct bind-mount probe confirmed that Docker creates the private test directory with UID 0 and mode 0700, and that UID 1000 cannot read the fixture inside.

| Status | Check | R2 evidence |
| --- | --- | --- |
| PASS | WW11-R03 | Reproduced the missing module with backend test dependencies alone. In a fresh Python 3.12.3 virtual environment with no checker imports initially available, the standalone lock passed `pip check` and validated 20 HTTP fixtures across 12 operations and two artifact bundles. The built release backend image had neither OpenAPI validator installed. |
| PASS | Backend CI | 479 tests passed in a separate backend-only Python 3.12 environment. |
| PASS | Frontend CI | Node 24.22.3 ran `npm ci`, typecheck, 78 tests, build and the production-only audit. The audit found zero production vulnerabilities. |
| PASS | Bootstrap regressions | Nine private Git and release binding tests passed. |
| PASS | Restricted Docker build | Images built from 0700 directories and 0600 files. Backend health passed as UID/GID 10001 and Nginx could read frontend assets. |
| PASS | WW11-R04 release and deployment smoke | The release smoke rejected a corrupted receipt, verified the restored checkpoint, and restored the original forecast plus the original image IDs. It also checked both manifest versions. The deployment smoke rejected the 503 candidate, restored the prior pair and verified that manual rollback retained a new incident. The shared integration temporary directory was empty after both harnesses completed as UID 1000. Only the short-lived checkpoint helpers used container root. |
| PASS | Static validation | Linux `actionlint` 1.7.11, `bash -n` and `git diff --check` passed. |
| NOT RUN | Hosted rerun and production | The fixes were verified locally. No updated hosted workflow or deployment ran. |

## WW-11-R3 production HTTP acceptance

Production baseline registration stopped at the public WHICH WAY health check with HTTP 403. At the time of diagnosis neither `active.json` nor `pending.json` existed and the production containers remained operational. The operator supplied the following diagnostic results. The public responses identified Cloudflare.

| Probe | Client or User-Agent | HTTP |
| --- | --- | ---: |
| Local WHICH WAY health | curl | 200 |
| Public WHICH WAY health | curl | 200 |
| Public WHICH WAY health | Default Python client | 403 |
| Public WHICH WAY health | `WhichWay-Release-Healthcheck/1.0` | 200 |
| Public UGV root | Default Python client | 403 |
| Public UGV root | `WhichWay-Release-Healthcheck/1.0` | 200 |

The shared release HTTP opener now sends `User-Agent: WhichWay-Release-Healthcheck/1.0` on health, access-control and independent UGV availability probes. The existing TLS verification, disabled proxy discovery, redirect rejection, status and JSON checks, timeouts, retries and rollback behavior still apply.

The local regression reproduced `Python-urllib/3.12` on both loopback probes before the fix. After the fix, verification ran on Ubuntu WSL2 with ext4, Python 3.12.3 and UID 1000.

| Status | Check | R3 evidence |
| --- | --- | --- |
| PASS | HTTP acceptance regressions | Six tests checked the exact header on health and availability requests, valid JSON, rejection of 403 and redirects, rejection of invalid health payloads, and acceptance of explicitly expected 401 and 404 responses. |
| PASS | Bootstrap regressions | All nine existing tests passed. Both suites run in the integration CI job. |
| PASS | Deployment and rollback smoke | The local UGV fixture required the exact header. The smoke rejected the 503 candidate, restored the prior pair and verified manual rollback preserved a new incident. |
| PASS | Release and restrictive-permissions smoke | Both manifest versions, checkpoint verification and restore, and backend execution as `10001:10001` from a restrictive source context passed. The integration temporary directory was empty after cleanup. |
| PASS | Static checks | Linux `actionlint` 1.7.11, `bash -n` and `git diff --check` passed. |
| NOT RUN | Hosted hotfix CI and production | Production registration, live HTTPS probes and deployment were outside this run. |
