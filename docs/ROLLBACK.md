# Backup and rollback

A checkpoint ties SQLite and published forecast bundles to an exact approved checkout and two Docker image IDs. Store it on private durable storage. Pause ingress and stop backend writers so the database and published artifacts come from one state. The [SQLite backup API](https://www.sqlite.org/backup.html) copies the database.

## Registered production rollbacks

The [WW-11 deployer](CI_CD.md) records the active and previous snapshot directory names in `/opt/which-way/.ww-release/active.json`. Each `receipt.json` identifies its revision, version, image references and exact image IDs. A pre-deployment checkpoint under `/var/backups/which-way` includes the previous configuration, receipt and verified `db-state/state`.

The deployer can reuse the existing named volumes when the backend application tree, Dockerfile, package metadata and requirements lock match. For a reviewed data implementation change, add the two exact full revisions, separated by one space, to the root-owned `0600` file `/etc/which-way/rollback-compatible` only after verifying **both** compatibility directions through isolated upgrade and rollback. That procedure includes data written after the upgrade. If compatibility is uncertain, leave the current release in service and plan the fresh-volume procedure below.

Record the approved pair from the administrator session after review. The two values come from the registered receipt and the reviewed release SHA.

~~~bash
read -r -p 'Registered revision: ' previous_sha
read -r -p 'Approved release revision: ' release_sha
[[ "$previous_sha" =~ ^[0-9a-f]{40}$ && "$release_sha" =~ ^[0-9a-f]{40}$ ]] && {
  sudo touch /etc/which-way/rollback-compatible
  sudo chown root:root /etc/which-way/rollback-compatible
  sudo chmod 0600 /etc/which-way/rollback-compatible
  printf '%s %s\n' "$previous_sha" "$release_sha" | sudo tee -a /etc/which-way/rollback-compatible >/dev/null
}
~~~

For an intentional return to the immediately previous compatible release, use the administrator session. It checkpoints the current state and runs the normal acceptance checks using the previous pair. For an interrupted transaction with `pending.json`, recover the prior registered release first.

~~~bash
sudo cat /opt/which-way/.ww-release/active.json
# Choose the operation that applies.
sudo /usr/local/sbin/which-way-release rollback
# If an interrupted transaction is recorded, run this instead.
sudo /usr/local/sbin/which-way-release recover
~~~

Capture a separate `docker image save` archive of the initially registered local image pair. Use the references and image IDs from the registered receipt. Keep the initial local baseline through the GHCR migration, at least the three most recent successful image pairs and corresponding checkpoints, and all checkpoint copies for 30 days. Always retain the active and previous pairs and any release named in a pending journal. Remove specific expired snapshots or image references only after an administrator checks these records, storage and backup retention. The deployer performs no automatic pruning. Store off-host backups under the existing access and retention policy.

If the same-volume policy blocks rollback, preserve the current volumes and follow the fresh-volume procedure. A checkpoint restores a specific point in time. Reconcile new incidents and forecasts and agree on a cutover before switching traffic. Routine updates must never remove the live named volumes.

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

ww stop backend
ww run --rm --no-deps --user 0 \
  -v "$PWD/deploy/release_state.py:/ops/release_state.py:ro" \
  -v "$backup/db-state:/backup" \
  backend python /ops/release_state.py backup
ww up --no-build --detach --wait --wait-timeout 90
~~~

The backup validates SQLite integrity, completed forecast receipts, private Road Clock seals and checksums for each checkpoint file. It retains healthy finalized forecast bundles and their database state. Raw or prepared imports, staging, and quarantined bundles are outside this synthetic demo backup. Keep the previous checkout and provision its credentials and TLS separately. Record the incident ID, forecast ID, manifest version and a representative route request. Reopen ingress after checking health. On failure, keep the current volumes and restore service with the prior configuration before investigating.

## Restore and cut over

Use the recorded Git checkout and previous image references. Copy the protected `release.env` to `.env.release.restored` and choose a free loopback port (for example 8081). Use a new Compose project or a fresh host. Restore requires empty target volumes.

~~~bash
(cd "$backup" && sha256sum --check images.sha256)
docker image load --input "$backup/images.tar"
docker image inspect --format '{{.Id}}' "$backend_image" "$frontend_image" | diff - "$backup/image-ids"

previous() { docker compose --env-file .env.release.restored -f compose.release.yaml -p which-way-restored "$@"; }
previous config --quiet
previous run --rm --no-deps --user 0 \
  -v "$PWD/deploy/release_state.py:/ops/release_state.py:ro" \
  -v "$backup/db-state:/backup:ro" \
  backend python /ops/release_state.py verify
previous run --rm --no-deps --user 0 \
  -v "$PWD/deploy/release_state.py:/ops/release_state.py:ro" \
  -v "$backup/db-state:/backup:ro" \
  backend python /ops/release_state.py restore
previous up --no-build --detach --wait --wait-timeout 90
~~~

Verify health, the recorded incident and completed forecast, manifest version, all referenced layers and their forecast IDs. Repeat the recorded route at the same model departure time. Preserve the newer volumes for any authorized recovery of work created after the checkpoint. Pause external writes, change the reverse proxy upstream to the restored loopback port, test and reload the proxy, and repeat external checks before reopening ingress. Keep persistent volumes through routine updates and rollback.

Reproduce the isolated local exercise with `python -m deploy.release_smoke`. It creates separate projects for the original and restored instances. The update uses changed image labels with the same application code. The exercise checks archive restoration by image ID, rejection of a damaged checkpoint, the restored forecast and route, and exclusion of an incident created after the checkpoint.
