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
