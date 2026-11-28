# WW-11 CI/CD and server provisioning

GitHub Actions tests pull requests and updates to protected `main`. The release workflow reuses CI for the exact requested first-parent main SHA, builds the two Linux AMD64 images on GitHub-hosted runners, and verifies the published digests and OCI source, revision and version. Tags use `sha-FULL_SHA` for discovery. The VPS pulls and starts the digests. Runtime provisioning and the production Environment are separate actions for the owner after review.

## Before provisioning

- Use `vmi3780005`, the existing Ubuntu 24.04 host with Docker Engine/Compose, Python 3, Git, OpenSSH and sudo. Keep `which-way-release`, its default project bridge, its two named volumes, the Operator credential file and the existing Cloudflare route. The SSH account and the script never use the UGV project's configuration or Docker resources.
- Use a root-controlled checkout for staging `/opt/which-way`. The running local-image baseline must still be `08e13d31c86b8ef8044f87475ec3d3f5e0d9463b`; the script compares the current release Compose, Nginx and checkpoint source against those Git objects. Review deviations before registration.
- Record the existing UGV public HTTPS health URL that reliably returns 200 without a redirect. Only this anonymous probe touches UGV. Confirm its URL over the existing admin channel. The script checks WHICH WAY at `https://whichway.worldarchive.uk` and on `127.0.0.1:12781`.
- Verify `/opt/which-way/.env.release` includes port `12781`, preview `1`, margin `60`, and the Operator credential path `/etc/which-way/operator.htpasswd`. Keep its current local-image settings for baseline discovery. Keep `/etc/which-way/compose.resources.yaml` resource-only, with a positive CPU and memory limit for each service. The deployer verifies effective CPU, memory and any configured PID limit on the running containers.
- Use an independently reviewed checkout of WW-11 as the **installation source**, separate from the currently running checkout. Run the commands below through the existing administrator session. Configure GitHub only after securing and testing the host-side entry point.

## One-time VPS commands

On a trusted workstation, create a dedicated Ed25519 key for GitHub Actions. Transfer only its public half to the administrator through the approved channel. The existing repo read-only deploy key stays separate. The root deployer fetches the public main history over HTTPS.

~~~bash
ssh-keygen -t ed25519 -N '' -C 'which-way GitHub Actions production' -f ./which-way-actions
ssh-keygen -lf ./which-way-actions.pub
~~~

On the VPS, point the two placeholders to files available to the administrator. Run the account creation and state initialization once. Verify the parent directories of the checkout, config and backup paths are root-controlled.

~~~bash
reviewed_checkout='/absolute/path/to/reviewed-ww11-checkout'
actions_public_key='/absolute/path/to/which-way-actions.pub'

sudo useradd --system --home-dir /var/lib/which-way-ssh --shell /bin/sh whichway-deploy
sudo passwd -l whichway-deploy
sudo install -d -o root -g root -m 0755 /var/lib/which-way-ssh /var/lib/which-way-ssh/.ssh /usr/local/libexec
sudo install -o root -g root -m 0755 "$reviewed_checkout/deploy/ssh_release.sh" /usr/local/libexec/which-way-release-ssh
sudo install -o root -g root -m 0755 "$reviewed_checkout/deploy/deploy_release.py" /usr/local/sbin/which-way-release
ssh-keygen -lf "$actions_public_key"
printf 'restrict,command="/usr/local/libexec/which-way-release-ssh" %s\n' "$(cat "$actions_public_key")" \
  | sudo tee /var/lib/which-way-ssh/.ssh/authorized_keys >/dev/null
sudo chown root:root /var/lib/which-way-ssh/.ssh/authorized_keys
sudo chmod 0644 /var/lib/which-way-ssh/.ssh/authorized_keys

policy=$(mktemp)
printf '%s\n' 'whichway-deploy ALL=(root) NOPASSWD: NOSETENV: /usr/local/sbin/which-way-release ""' > "$policy"
sudo visudo -cf "$policy"
sudo install -o root -g root -m 0440 "$policy" /etc/sudoers.d/whichway-deploy
rm -f "$policy"
sudo visudo -c
id whichway-deploy
sudo -l -U whichway-deploy

sudo install -d -o root -g root -m 0700 /opt/which-way/.ww-release /etc/which-way/docker /var/backups/which-way
sudo namei -l /opt/which-way/.ww-release /etc/which-way/docker /var/backups/which-way
sudo -H docker --config /etc/which-way/docker compose version
sudo chown root:root /opt/which-way/.env.release /etc/which-way/compose.resources.yaml
sudo chmod 0600 /opt/which-way/.env.release /etc/which-way/compose.resources.yaml
sudo git init --bare /opt/which-way/.ww-release/main.git
read -r -p 'Confirmed UGV HTTPS health URL: ' ugv_health
printf '%s\n' "$ugv_health" | sudo tee /etc/which-way/ugv-health-url >/dev/null
sudo chown root:root /etc/which-way/ugv-health-url
sudo chmod 0600 /etc/which-way/ugv-health-url

sudo /usr/local/sbin/which-way-release register
sudo cat /opt/which-way/.ww-release/active.json
~~~

Validate the effective SSH configuration with `sudo sshd -t` and `sudo sshd -T -C user=whichway-deploy,host=localhost,addr=127.0.0.1`. The new account uses only its root-owned restricted public key. Verify there is no other authorized-key source for this account, its password stays locked, and `id` shows no Docker or administrative membership. The key's `restrict` option disables forwarding, PTY and user rc. The sudoers empty argument string allows only execution with zero arguments. The wrapper sends a bounded deployment line on stdin. Root administration verbs require an administrator session. [OpenSSH authorized keys](https://man.openbsd.org/sshd#AUTHORIZED_KEYS_FILE_FORMAT) · [sudoers command arguments](https://www.sudo.ws/docs/man/sudoers.man/)

Identify the server's ED25519 host-key fingerprint via the trusted admin console.

~~~bash
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
~~~

On the workstation, obtain the matching known-host line using the real SSH hostname and port. Compare the fingerprint against the trusted console **before** using the line. For a non-default port use the line with `[hostname]:port`. Keep pinned verification when testing.

~~~bash
read -r -p 'Production SSH hostname: ' vps_host
read -r -p 'Production SSH port: ' vps_port
ssh-keyscan -t ed25519 -p "$vps_port" "$vps_host" > ./which-way-known-hosts
ssh-keygen -lf ./which-way-known-hosts
ssh -F /dev/null -o StrictHostKeyChecking=yes -o GlobalKnownHostsFile=/dev/null \
  -o UserKnownHostsFile=./which-way-known-hosts -o IdentitiesOnly=yes -o BatchMode=yes -o HostKeyAlgorithms=ssh-ed25519 \
  -i ./which-way-actions -T -p "$vps_port" "whichway-deploy@$vps_host" 'invalid'
~~~

The last command should reach the forced command and exit 2. Verify that `sudo -l -U whichway-deploy` shows only the zero-argument entry point. Keep the public Cloudflare/TLS setup and the UGV SSH account untouched.

## GitHub configuration and GHCR migration

| Scope | Name | Value |
| --- | --- | --- |
| Repository variable | `ENABLE_AUTO_DEPLOY` | Set `false` initially. Enable with the literal `true` only after the first accepted manual release. |
| Environment | `production` | Permit deployment from protected `main`. Enable required reviewers and prevent self-review where the repository plan supports those gates. |
| Environment variable | `VPS_DEPLOY_HOST` | Reachable SSH DNS name or IPv4 address (the same host as the known-host entry). |
| Environment variable | `VPS_DEPLOY_PORT` | SSH port, for example `22`. |
| Environment secret | `VPS_DEPLOY_SSH_KEY` | Dedicated key's private half, stored directly in GitHub. |
| Environment secret | `VPS_DEPLOY_KNOWN_HOSTS` | One independently verified `hostname ssh-ed25519 public-key` line, using the bracketed host form on a non-default port. |

Require the CI jobs on `main` through branch protection. Restrict GHCR package writers to the trusted release automation and authorized maintainers. OCI labels are identity checks on images read from those repositories. They are self-declared metadata, so protected main and trusted package writers are part of the security boundary. The publishing job uses only the built-in `GITHUB_TOKEN`. The deploy job receives the production SSH key. PR jobs receive neither production secrets nor package-write permission. [GitHub Environments](https://docs.github.com/en/actions/deployment/targeting-different-environments/managing-environments-for-deployment) · [GHCR permissions and authentication](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

1. Check that registration recorded the two **currently running** image IDs and set root-owned local rollback tags. It leaves the running services and their volumes in place. Save a separately retained archive of those two local images using the [rollback procedure](ROLLBACK.md).
2. Confirm GHCR access on the VPS before the first cutover. For public images, check `sudo -H docker --config /etc/which-way/docker pull --platform linux/amd64 ghcr.io/bohdanboriak/which-way-backend@sha256:<published-digest>` and the equivalent frontend command once a reviewed workflow publishes them. For private packages, use a service identity with access to just these packages and a classic token limited to `read:packages`. Stock Docker's credential config can store reversible credentials, so keep it under the protected root-only directory or use an approved root credential helper. Enter the token over the admin session via stdin and do not store it in GitHub workflow secrets.

~~~bash
read -r -p 'Read-only GHCR account: ' registry_user
read -r -s -p 'Read-only GHCR token: ' registry_token
printf '\n'
printf '%s\n' "$registry_token" | sudo -H docker --config /etc/which-way/docker login ghcr.io --username "$registry_user" --password-stdin
unset registry_token
~~~

3. Verify compatibility between the registered baseline and the approved first release in both directions. This iteration changes the backend Dockerfile permissions, so the release owner must record that exact pair in `/etc/which-way/rollback-compatible`. Check the difference and both update directions in an isolated environment before recording the pair. The approvals file is root-managed because it controls whether existing state can be shared. [Compatible rollback](ROLLBACK.md#registered-production-rollbacks)
4. Run **Release → Run workflow** on `main` with the full approved SHA containing WW-11. Keep automatic deployment disabled for this run. Exact-revision CI must succeed before publishing. Inspect the two digest outputs and approve the `production` job when an environment approval is configured. For a private registry verify both digest pulls before releasing the approval.
5. Confirm the resulting `active.json` and receipt agree with the GitHub evidence. Check the unaffected UGV probe and retained local baseline. Enable the repository flag only after successful manual acceptance and independent review. Subsequent main updates run the same validation and guarded deployment. GitHub serializes production jobs without canceling the running job. Its default queue can replace an older pending job. [GitHub concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)

## Operation and failure diagnosis

The server snapshots the exact Git Compose, Nginx and checkpoint files. Snapshots copy the current server environment and resource override and pin the image pair in a generated env overlay. Routine deployment uses the protected snapshot rather than running Compose from the original checkout. The script pulls and inspects images before interrupting service, stops ingress then the writer, verifies a checkpoint, starts the pair with local pull/build disabled and records activation after complete acceptance. Keep the original `.env.release` as host settings input. Manage future config changes through the same review process.

Read the release job output for the phase and acceptance failure. Using an admin session, inspect `/opt/which-way/.ww-release/{active,pending}.json`, retained snapshots and `docker compose` logs for project `which-way-release`. Never dump `.env.release` or the Docker auth config into CI logs. A pending journal blocks subsequent SSH deployments. After diagnosing an interrupted run, use `sudo /usr/local/sbin/which-way-release recover`. If unrelated external checks are failing, recovery can start the old pair and retain the journal until the complete acceptance passes. [Manual rollback and retention](ROLLBACK.md)

Update the installed deployer and forced command only from a separately reviewed checkout with an administrator. The runtime deployer executes only its installed entry point on the host. The checkpoint implementation from the previous release runs in its existing backend image with explicit mounts. Changes to the data implementation require a root-recorded compatibility decision before same-volume cutover.
