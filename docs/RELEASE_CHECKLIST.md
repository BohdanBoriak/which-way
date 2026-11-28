# v0.1.0 demonstration acceptance

Release base: `cc9eae451fbf870272ec39ebe1e8efa303871cd8`. The GitHub audit on 2026-11-28 found `main` at that base and one open PR, [frontend PR #8](https://github.com/BohdanBoriak/which-way/pull/8). The local candidate uses the base frontend for infrastructure checks. UI acceptance requires the approved integrated frontend.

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
| BLOCKED | Integrated frontend Docker build, tests and asset scan | Run on the approved frontend with the release configuration after PR #8. |
| BLOCKED | Operator acceptance | Create the incident, launch the forecast, render hazard frames and Road Clock, complete EWSS UI round trip. Confirm the interface uses the model clock. |
| BLOCKED | Manifest 1.1, Deadline Map and route comparisons in release | Enable preview after verifying frontend support. Load all five roles and test Fastest, Static and Adaptive for the same inputs. The default remains 1.0. [WW-08 backend preview evidence](VALIDATION_REPORT.md) |
| BLOCKED | Citizen acceptance and Calm Mode | Open the linked incident, confirm modeled time, show Adaptive Routing and Calm Mode, and exercise `no_route` and `insufficient_data`. |
| NOT RUN | External computer and smartphone via HTTPS | Requires approved external host/endpoint, DNS and valid TLS. Verify the complete flow after deployment. |
| BLOCKED | Final tag or GitHub Release | Requires independent review, frontend integration and combined acceptance. |

Run the local release smoke with `python -m deploy.release_smoke` from the repository root with Docker available. Optional `--port` and `--restore-port` select free loopback ports. It builds from the checkout, uses disposable synthetic state and stops its test stacks. It retains their volumes. Use the [jury script](DEMO_SCRIPT.md) for post-integration acceptance and record the tested commit, browser/device, forecast ID and observed status. The prototype is experimental. Historical validation and user-study outcomes are pending.
