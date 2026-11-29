# Backup and rollback

A complete checkpoint ties both volume trees to the approved checkout, exact image IDs and storage generation. It includes incident and forecast SQLite state, Road Clock seals, live scenarios, prepared resources, public bundles, and other regular files in either volume. The SQLite backup API creates a standalone database after writers stop. A retained WAL or rollback journal is replayed in scratch space. [SQLite backup API](https://www.sqlite.org/backup.html)

## Registered production rollbacks

The [deployer](CI_CD.md) records the active and previous snapshot names in `/opt/which-way/.ww-release/active.json`. New receipts identify both volume names alongside the revision, version, image references and IDs. A legacy receipt implies the original Compose volume names. A pre-deployment checkpoint under `/var/backups/which-way` includes the previous configuration, receipt and verified `db-state/state`.

The administrator's `rollback` command is limited to the same generation with equal, verified backend fingerprints. It checkpoints the current state and preserves newer writes. Before activation, the deployer can recover the old pair against its untouched generation. After the activation commit, recovery moves forward on the committed generation and retries public readiness.

~~~bash
sudo cat /opt/which-way/.ww-release/active.json
# Choose the operation that applies.
sudo /usr/local/sbin/which-way-release rollback
# If an interrupted transaction is recorded, run this instead.
sudo /usr/local/sbin/which-way-release recover
~~~

Capture a separate `docker image save` archive of the initially registered local image pair. Use the references and IDs from the registered receipt. Keep the initial local baseline through GHCR migration, at least the three most recent successful image pairs and corresponding checkpoints, and all checkpoint copies for 30 days. Keep active, previous and pending generations, receipts and images. The deployer performs no automatic deletion. A future administrator-managed policy may review exact project-labeled retired generations against receipts, journals, backups and off-host retention before selecting particular expired items.

For cross-generation recovery, keep the active generation and take a fresh complete checkpoint while ingress and writers are stopped. Restore it to an isolated project. Inventory incidents, forecasts, live scenarios and prepared files added or changed since the desired rollback point. Require a separately approved forward repair or a tested migration that retains those writes in the intended target. Verify data relationships and public acceptance before a planned cutover. Retain both originals and the new checkpoint. A stale generation alone lacks changes accepted after the release.

## Capture a manual checkpoint

Use the `ww` function and current project from [deployment](DEPLOYMENT.md). Choose a new absolute checkpoint path and set both image references from the deployed configuration.

~~~bash
umask 077
backup='/srv/which-way-backups/checkpoint-id'
backend_image='which-way/backend:approved-version'
frontend_image='which-way/frontend:approved-version'
install -d -m 0700 "$backup" "$backup/db-state"
git rev-parse HEAD > "$backup/revision"
cp .env.release "$backup/release.env"
docker image inspect --format '{{.Id}}' "$backend_image" "$frontend_image" > "$backup/image-ids"
docker image save --output "$backup/images.tar" "$backend_image" "$frontend_image"
(cd "$backup" && sha256sum images.tar > images.sha256)

ww stop frontend
ww stop backend
ww run --rm --no-deps --pull never --user 0 \
  -v "$PWD/deploy/release_state.py:/ops/release_state.py:ro" \
  -v "$backup/db-state:/backup" \
  backend python /ops/release_state.py backup
ww run --rm --no-deps --pull never --user 0 \
  -v "$PWD/deploy/release_state.py:/ops/release_state.py:ro" \
  -v "$backup/db-state:/backup:ro" \
  backend python /ops/release_state.py verify
ww up --no-build --detach --wait --wait-timeout 90
~~~

Run `verify` with the same helper and a read-only backup mount before reporting success. A format 2 receipt records ownership, modes and hashes for both trees. The helper checks SQLite, incident/forecast relationships, live scenario loading, referenced prepared resources, publication receipts and Road Clock seals. Unexpected links or special files fail verification. Format 1 stores only SQLite and completed forecast bundles and is accepted for isolated recovery when its scenario references can be resolved. Record the incident ID, forecast ID and a representative routing request. Keep checkpoint data and image metadata on private durable storage.

## Restore and cut over

Use the recorded Git checkout and previous image references. Use the independently reviewed WW-CD-01 helper even with an older application image. Copy the protected `release.env` to `.env.release.restored`, pin the archived image references in it and choose a free loopback port such as 8081. Start from the original base Compose file. Omit any archived generation overlay so the new project gets its own empty volumes.

~~~bash
(cd "$backup" && sha256sum --check images.sha256)
docker image load --input "$backup/images.tar"
docker image inspect --format '{{.Id}}' "$backend_image" "$frontend_image" | diff - "$backup/image-ids"

previous() { docker compose --env-file .env.release.restored -f compose.release.yaml -p which-way-restored "$@"; }
previous config --quiet
previous run --rm --no-deps --pull never --user 0 \
  -v "$PWD/deploy/release_state.py:/ops/release_state.py:ro" \
  -v "$backup/db-state:/backup:ro" \
  backend python /ops/release_state.py verify
previous run --rm --no-deps --pull never --user 0 \
  -v "$PWD/deploy/release_state.py:/ops/release_state.py:ro" \
  -v "$backup/db-state:/backup:ro" \
  backend python /ops/release_state.py restore
previous up --no-build --detach --wait --wait-timeout 90
~~~

Verify health, the recorded incident, the forecast manifest and layers, and live scenarios. Repeat the recorded route at the same model departure time. Resolve writes made after the checkpoint under the data reconciliation policy before any separately authorized cutover.

Reproduce fresh-volume restore and corruption checks with `python -m deploy.release_smoke`. Reproduce the transaction and a real upgrade from the recorded production revision with `python -m deploy.deployment_smoke` in a checkout that contains the two specified commits.
