# Demonstration deployment

The target is `v0.1.0`. The established production configuration uses Ubuntu 24.04, `/opt/which-way`, project `which-way-release`, loopback port `12781`, and the existing Cloudflare Tunnel for `https://whichway.worldarchive.uk`. Manifest 1.1 preview is enabled with a 60 s modeled routing margin.

## Production updates

Use [WW-11 CI/CD](CI_CD.md) for the one-time host setup and migration from local images. After registration, routine production releases use the GitHub **Release** workflow and the exact image digests that passed the release gates. Keep automatic deployment disabled through the first approved manual release. Follow the [rollback runbook](ROLLBACK.md) to operate or recover the registered release. Track verified and pending checks in [release acceptance](RELEASE_CHECKLIST.md).

The existing tunnel, Operator credentials, resource override and named volumes are host configuration. The installed deployer captures release snapshots and does not require a working-tree update, a Docker build on the VPS or changes to the UGV application.

## Manual local or new demonstration host

Provide a Linux host with Docker Engine 28 or newer, Docker Compose with `up --wait`, Git, administrator access for the proxy and firewall, persistent disk for application and backup data, and a domain with a valid TLS certificate/key or approved HTTPS endpoint. The sample assumes the reverse proxy runs on the same host as Docker. Allow public HTTPS on 443, optionally 80 for redirects, and choose a free loopback port (8080 by default). See [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/) for loopback behavior.

From a clean checkout:

~~~bash
git fetch origin
git switch --detach <approved-release-sha>
git rev-parse HEAD
git status --short
install -m 0600 .env.release.example .env.release
~~~

Set the full `WHICH_WAY_RELEASE_REVISION`, a unique tag for each image (for example `which-way/backend:v0.1.0-<short-sha>`), the port and the absolute host credentials path. Clear conflicting shell exports. Keep the 60 s routing margin. Select `scenario_demo_01` when creating the incident. The scenario variable documents that choice for the operator. Start with Manifest 1.0. Enable `WHICH_WAY_EVACUATION_PREVIEW=1` only after confirming frontend support for Manifest 1.1, its deadline layer and the optional explanation response. Submit a fresh forecast after changing the flag. Existing bundles keep their versions.

Create a bcrypt operator credentials file using the system's `htpasswd` utility. The 0700 host directory protects the hash file, which must be readable by the Nginx worker in its mount. Use `-c` only to create a new file. Keep credentials outside build contexts and source control.

~~~bash
sudo install -d -m 0700 /etc/which-way
sudo htpasswd -B -c /etc/which-way/operator.htpasswd operator
sudo chmod 0644 /etc/which-way/operator.htpasswd

ww() { docker compose --env-file .env.release -f compose.release.yaml -p which-way-release "$@"; }
ww config --quiet
ww build
ww up --no-build --detach --wait --wait-timeout 90
ww ps
curl --fail --silent --show-error http://127.0.0.1:8080/api/health
~~~

Use the chosen port in the health request. Expect both containers healthy and `{"status":"ok"}`. Keep the project name stable to retain its volumes. The backend publishes no host port. Frontend Nginx mounts public artifacts read-only and has no private storage mount. Keep untrusted containers off this project network because the backend trusts forwarding headers from its project proxy. Docker rotates each container's logs at 10 MB with three files.

## HTTPS and public access

Adapt the [host Nginx example](../deploy/nginx/https-proxy.conf.example) to the actual hostname, TLS paths and loopback port. The host proxy replaces forwarded headers. Keep frontend loopback and the backend closed to external networks.

~~~bash
sudo nginx -t
sudo systemctl reload nginx
curl --fail --silent --show-error https://demo.example.invalid/api/health
curl --silent --show-error --output /dev/null --write-out '%{http_code}\n' https://demo.example.invalid/operator
curl --user operator --fail --silent --show-error --output /dev/null https://demo.example.invalid/operator
~~~

Use the real hostname. Expect 401 without credentials. The credential check prompts for a password. Use fresh browser sessions on an external computer and phone to test TLS and the [Citizen link and demo](DEMO_SCRIPT.md). Public access requires only HTTPS, while Operator pages, incident creation, forecast launch, alert encode/decode and route calls with any query require operator credentials. Citizen routes without a query, published artifacts, and incident and forecast reads remain public.

Use synthetic inputs and shareable incident IDs. Keep credentials and personal coordinates out of URLs and logs. Release Nginx logs method, normalized path, status and size. Review any host proxy logging or separate telemetry. SQLite, private storage, staging, unlisted artifact filenames and directory browsing are excluded. Requests are capped at 64 KiB. Forecast launch permits 1 request/s plus a burst of 3. Incident creation, route calculations and CAMF operations share 5 requests/s plus a burst of 12. The host proxy usually appears as one peer, so the limits can apply collectively. A burst beyond the allowance receives 429. This demo provides local CAMF encoding and decoding. [Backup and rollback](ROLLBACK.md)
