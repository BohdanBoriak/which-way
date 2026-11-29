# WW-CD-01 autonomous deployment review

## Revisions

| Role | Full Git revision |
| --- | --- |
| Last confirmed production application | `1639404aaa2753b49bb479acf6b382de719ade67` |
| Fetched and reviewed `origin/main` | `f9355526d945e181d0e2a2c1a0f5d63a7a2845bf` |
| Implementation branch | `infra/ww-cd-01-autonomous-deployment` |

The old deployer required identical backend fingerprints or a bidirectional revision pair in the host compatibility file. Every changed backend fingerprint could therefore block automated delivery, even when the new backend could read or migrate the existing data. It also required the old application to pass public acceptance before attempting a repair. The old checkpoint captured SQLite and selected published forecast bundles. Live definitions, prepared resources and other persisted volume files were outside its inventory.

## Storage and release decisions

| Source and candidate fingerprints | Storage action |
| --- | --- |
| Four valid Git object IDs match | Reuse the active private/public volumes and retain the verified checkpoint. |
| Any difference or unknown fingerprint | Checkpoint both stopped volumes, restore into a freshly allocated private/public pair, start the candidate and verify the migrated state. |

Legacy receipts imply `which-way-release_private_storage` and `which-way-release_public_artifacts`. New receipts store the exact identities. The host generates a random namespace and derives both volume names from the fixed project name. It validates local-driver volume labels, Compose mount targets and resource limits, the two approved image identities, and available filesystem capacity. The saved resource override and effective CPU, memory and PID configuration carry forward. The frontend's public artifacts mount stays read-only.

The private store includes `incidents.sqlite3` and its sealed Road Clock rows, `live_scenarios/`, `prepared/` inputs and required resources. The public store includes forecast bundles and operational staging and quarantine paths. Format 2 inventories both trees with file hashes, Unix owners and modes. The SQLite backup API records a standalone snapshot while writers are stopped. If a journal remains, SQLite replays it in scratch storage. The restore checks the inventory and loads relationships using the source application's schema before the candidate gets the opportunity to run its own migrations. Acceptance verifies that existing incidents, completed forecasts and live scenarios still load and that catalog and security probes pass. Format 1 remains readable for older checkpoints whose scenario references can be resolved.

## Transaction and recovery

1. Validate the candidate and prior identity, exact volumes, host loopback staging port and disk headroom. Write the prepared journal and stop frontend ingress before stopping the backend.
2. Verify no container has either source volume mounted. Record `writers_stopped`, capture and verify the checkpoint, and record `checkpoint_verified`. With changed fingerprints, allocate and verify the generated pair and durably record completion of the copy.
3. Start the candidate project on loopback 12782. The existing Cloudflare Tunnel reaches port 12781. Run health, catalog, Operator authentication, Citizen entry, private-path, staging-path and UGV probes and validate the copied application state before committing.
4. Atomically update `active.json`, then reopen the normal port and rerun public acceptance. After validation, remove the pending journal durably.
5. Before commit, recovery restores the previous images and original volumes. After commit, recovery keeps the committed generation and retries ingress and public readiness. Retrying recovery is safe after completion. An authorized newer deployment can recover a structurally intact current release even if application availability is degraded.

Previous generations and checkpoints are retained. A post-commit cross-generation rollback requires a separately tested data reconciliation plan that preserves newer writes. No destructive garbage collector was introduced.

## Changed files

| Area | Files |
| --- | --- |
| Installed tools | `deploy/deploy_release.py`, `deploy/release_state.py` |
| Verification | `deploy/test_storage_generations.py`, `deploy/deployment_smoke.py`, `deploy/release_smoke.py`, `deploy/checkpoint_smoke.py`, `.github/workflows/ci.yml` |
| Runbooks and evidence | `docs/CI_CD.md`, `docs/ROLLBACK.md`, `docs/DEPLOYMENT.md`, this report |

## Verification

| Check | Result |
| --- | --- |
| Full backend pytest | PASS locally, 868 passed and 1 skipped |
| Frontend CI commands | PASS locally, 266 tests in 32 files, typecheck and production build passed, production dependency audit found zero vulnerabilities |
| Contract checker | PASS, 43 HTTP fixtures across 18 operations and two artifact bundles |
| POSIX deployment/bootstrap regressions | PASS, 32 tests |
| Restrictive Docker permissions smoke | PASS, ordinary Linux user, backend UID:GID 10001:10001 and readable frontend assets |
| Full deployment-generation Docker smoke | PASS in Linux. Exact production-to-main upgrade, three cloned activations, two isolated SQLite migrations, live scenario and prepared-resource retention, a rejected migrated candidate, an unhealthy-release repair, frontend-only reuse, and same-generation rollback |
| Docker interruption recovery | PASS. Recovered after ingress shutdown, verified copy and activation commit. Repeated recovery was safe. A separately started, project-labeled orphan helper was removed by the scoped recovery filter |
| Docker release checkpoint and restore smoke | PASS in Linux with locally built images, including checkpoint format 2, receipt corruption rejection, both manifest versions, restart and restored forecast/routing |
| Workflow lint and Bash syntax | PASS for the workflows, SSH wrapper and administrator installation example |
| GitHub-hosted CI for this branch | NOT RUN |
| VPS, production GHCR credentials and production activation | NOT RUN |

Package registry timeouts interrupted the initial WSL build attempts. The passing Linux runtime smokes used locally built images verified by their exact revisions and IDs. The restrictive-permissions smoke built and ran both roles under the ordinary Linux user. In the deployment smoke, the unrelated availability check used an isolated UGV fixture. The recorded production UGV service was outside the test.

## Installation and known limits

The one-time administrator procedure verifies both independently reviewed script hashes, holds the deployment lock, refuses an unfinished transaction, saves the installed entry point and active metadata, and installs the root-controlled helper. Existing registered images, metadata and volumes remain in place. It requires Docker Engine with safe loopback bindings, Docker Compose, local named volumes and an unused port 12782. The Cloudflare Tunnel must continue forwarding to 12781. [Installation and recovery steps](CI_CD.md#one-time-ww-cd-01-administrator-migration)

Cutover has downtime while ingress and backend writers are stopped and storage is copied. Invalid state, unsupported filesystem entries, low disk space, failed migrations and missing image identities fail the deployment. The capacity estimate covers checkpoint and copy space with reserve. The inventory verifies Unix modes and numeric ownership on regular files and directories. It does not attest extended attributes or ACLs. A future change to the catalog, SQLite or publication interfaces used by the verifier may require a separately reviewed helper update. Administrators still manage capacity and off-host backups. An interruption can require a new authorized dispatch or the administrator's recovery command. Public readiness errors after commit require forward recovery on the active generation. The host's real volume contents, tunnel mapping and container limits have not been revalidated through VPS access for this change.

**GO for independent code review. NO-GO for production activation at this stage.** Require independent review, successful GitHub-hosted CI, the one-time administrator installation, and a confirmed staged first release before enabling automatic deployment.
