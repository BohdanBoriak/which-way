# Backup and rollback

A checkpoint ties SQLite and published forecast bundles to an exact approved checkout and two Docker image IDs. Store it on private durable storage. Pause ingress and stop backend writers so the database and published artifacts come from one state. The [SQLite backup API](https://www.sqlite.org/backup.html) copies the database.

## Capture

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
