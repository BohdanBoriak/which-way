# WW-11 CI/CD and server provisioning

GitHub Actions checks pull requests and updates to protected `main`. Releases validate an exact first-parent main SHA, publish two Linux AMD64 images, and verify their digests and OCI identity. Publish-only records the pair. A second manual dispatch deploys that pair. The VPS rechecks private Git history and image identity before changing service.

## Before provisioning

- Use `vmi3780005`, the existing Ubuntu 24.04 host with Docker Engine/Compose, Python 3, Git, OpenSSH and sudo. Keep `which-way-release`, its default project bridge, its two named volumes, the Operator credential file and the existing Cloudflare route. The SSH account and the script never use the UGV project's configuration or Docker resources.
- Use a root-controlled checkout for staging `/opt/which-way`. The running local-image baseline must still be `08e13d31c86b8ef8044f87475ec3d3f5e0d9463b`; the script compares the current release Compose, Nginx and checkpoint source against those Git objects. Review deviations before registration.
- Record the existing UGV public HTTPS health URL that reliably returns 200 without a redirect. Only this anonymous probe touches UGV. Confirm its URL over the existing admin channel. The script checks WHICH WAY at `https://whichway.worldarchive.uk` and on `127.0.0.1:12781`.
- Verify `/opt/which-way/.env.release` includes port `12781`, preview `1`, margin `60`, and the Operator credential path `/etc/which-way/operator.htpasswd`. Keep its current local-image settings for baseline discovery. Keep `/etc/which-way/compose.resources.yaml` resource-only, with a positive CPU and memory limit for each service. The deployer verifies effective CPU, memory and any configured PID limit on the running containers.
- Use an independently reviewed checkout of WW-11 as the **installation source**, separate from the currently running checkout. Run the commands below through the existing administrator session. Configure GitHub only after securing and testing the host-side entry point.

## One-time VPS commands

The Actions-to-VPS key and the VPS-to-GitHub repository key serve different purposes. Reuse `/etc/which-way/github_deploy_ed25519` and `/etc/which-way/github_known_hosts` for private Git access. The fixed fetch URL is `git@github.com:BohdanBoriak/which-way.git`. The OCI source label remains `https://github.com/BohdanBoriak/which-way`.

Reuse the separate Actions-to-VPS key if already provisioned. For a new Actions-to-VPS identity, create a distinct Ed25519 key on a trusted workstation and transfer only its public half to the administrator.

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
~~~

If the account and paths already exist, install the reviewed `deploy/deploy_release.py` at `/usr/local/sbin/which-way-release` with the same root-owned 0755 mode. Reuse the account, key files and sudoers policy.

### Private Git preflight on the VPS

Run this read-only preflight before registration. Expect one SHA followed by `refs/heads/main`. Both files must be root-owned, nonempty regular files. The key must be mode 0600 or 0400. The known-host file must be readable by root, non-executable and writable only by root, for example mode 0644 or 0600. The deployer repeats the file checks on every fetch.

~~~bash
sudo stat -c '%a %U:%G %n' /etc/which-way/github_deploy_ed25519 /etc/which-way/github_known_hosts
sudo env -i PATH=/usr/bin:/bin HOME=/root GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
  GIT_SSH_VARIANT=ssh GIT_TERMINAL_PROMPT=0 \
  GIT_SSH_COMMAND='/usr/bin/ssh -F /dev/null -i /etc/which-way/github_deploy_ed25519 -o UserKnownHostsFile=/etc/which-way/github_known_hosts -o GlobalKnownHostsFile=/dev/null -o IdentityAgent=none -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o PreferredAuthentications=publickey -o ConnectTimeout=15' \
  /usr/bin/git ls-remote --exit-code git@github.com:BohdanBoriak/which-way.git refs/heads/main
~~~

If the preflight fails, check the existing key's read-only grant on this private repository and the verified GitHub host entries. Registration requires a successful preflight. [OpenSSH client settings](https://man.openbsd.org/ssh_config)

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
| Environment | `production` | Permit deployment from protected `main`. Required reviewers and prevention of self-review are optional when supported by the plan. |
| Environment variable | `VPS_DEPLOY_HOST` | Reachable SSH DNS name or IPv4 address (the same host as the known-host entry). |
| Environment variable | `VPS_DEPLOY_PORT` | SSH port, for example `22`. |
| Environment secret | `VPS_DEPLOY_SSH_KEY` | Dedicated key's private half, stored directly in GitHub. |
| Environment secret | `VPS_DEPLOY_KNOWN_HOSTS` | One independently verified `hostname ssh-ed25519 public-key` line, using the bracketed host form on a non-default port. |

Require CI on `main` through branch protection. Restrict GHCR package writers to trusted release automation and maintainers. The publish job uses the built-in `GITHUB_TOKEN`. The production job receives the VPS SSH key. The first release uses two explicit manual dispatches and works without an Environment approval feature. [GitHub Environments](https://docs.github.com/en/actions/deployment/targeting-different-environments/managing-environments-for-deployment) · [GHCR authentication](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

1. **Register the running local-image baseline** after the private Git preflight. Check that the receipt captures both running image IDs. Retain the local image archive. [Rollback and retention](ROLLBACK.md)

   ~~~bash
   sudo /usr/local/sbin/which-way-release register
   sudo cat /opt/which-way/.ww-release/active.json
   ~~~

2. **Publish only.** In **Release → Run workflow**, select `main` and enter the approved full `revision`. Set `publish_only=true` and leave both publication fields blank. Wait for the run to succeed. Record its numeric run ID, attempt, revision and both digest references from the summary. The production job is skipped, so this run can proceed before the VPS SSH secrets are configured.
3. **Configure private GHCR access** on the VPS using a service identity authorized for both packages and a classic token limited to `read:packages`. This scope is for GHCR. Keep Docker's credential store in its root-only directory or use an approved credential helper.

~~~bash
read -r -p 'Read-only GHCR account: ' registry_user
read -r -s -p 'Read-only GHCR token: ' registry_token
printf '\n'
printf '%s\n' "$registry_token" | sudo -H docker --config /etc/which-way/docker login ghcr.io --username "$registry_user" --password-stdin
unset registry_token
~~~

4. **Verify both digest pulls.** Use each role's digest from the run summary. Confirm that both images declare the reviewed revision, OCI source and release version.

   ~~~bash
   read -r -p 'Backend digest (sha256:...): ' backend_digest
   read -r -p 'Frontend digest (sha256:...): ' frontend_digest
   (
     set -e
     [[ "$backend_digest" =~ ^sha256:[0-9a-f]{64}$ && "$frontend_digest" =~ ^sha256:[0-9a-f]{64}$ ]]
     backend_ref="ghcr.io/bohdanboriak/which-way-backend@$backend_digest"
     frontend_ref="ghcr.io/bohdanboriak/which-way-frontend@$frontend_digest"
     sudo -H docker --config /etc/which-way/docker pull --platform linux/amd64 "$backend_ref"
     sudo -H docker --config /etc/which-way/docker pull --platform linux/amd64 "$frontend_ref"
     sudo -H docker --config /etc/which-way/docker image inspect \
       --format '{{json .RepoDigests}} {{json .Config.Labels}}' "$backend_ref" "$frontend_ref"
   )
   ~~~

5. **Record compatibility.** Verify both update directions between the registered baseline and the approved release. Record the full SHA pair in the root-owned `/etc/which-way/rollback-compatible`. The WW-11 Dockerfile permissions fix changes a file covered by this gate. [Compatibility commands](ROLLBACK.md#registered-production-rollbacks)
6. **Deploy the validated pair.** Dispatch **Release** on `main` again with the same full `revision`, `publish_only=false`, and the reviewed `publication_run_id` and `publication_run_attempt`. This dispatch skips the build and publish jobs. It reads the record for exactly that successful publish-only attempt. A rerun of the publishing workflow does not change the selection. If the artifact is missing or expired, review a new explicit publish-only run before deploying. Retention is 30 days, subject to repository policy. Keep `ENABLE_AUTO_DEPLOY=false`. [Workflow run attempt API](https://docs.github.com/en/rest/actions/workflow-runs#get-a-workflow-run-attempt) · [GitHub CLI artifact download](https://cli.github.com/manual/gh_run_download)
7. **Verify health.** Confirm the active receipt matches the reviewed SHA and both digests. The deployer also checks access guards, resource limits and the configured UGV URL. Recheck local and public health as administrator.

   ~~~bash
   sudo cat /opt/which-way/.ww-release/active.json
   curl --fail --silent --show-error http://127.0.0.1:12781/api/health
   curl --fail --silent --show-error https://whichway.worldarchive.uk/api/health
   ~~~

8. **Enable automatic deployment** by setting `ENABLE_AUTO_DEPLOY=true` after manual acceptance and independent review. Later main updates validate, publish and deploy the verified pair. GitHub serializes production jobs and its default queue can replace an older pending job. [GitHub concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)

## Operation and failure diagnosis

The server snapshots the exact Git Compose, Nginx and checkpoint files. Snapshots copy the current server environment and resource override and pin the image pair in a generated env overlay. Routine deployment uses the protected snapshot rather than running Compose from the original checkout. The script pulls and inspects images before interrupting service, stops ingress then the writer, verifies a checkpoint, starts the pair with local pull/build disabled and records activation after complete acceptance. Keep the original `.env.release` as host settings input. Manage future config changes through the same review process.

Read the release job output for the phase and acceptance failure. Using an admin session, inspect `/opt/which-way/.ww-release/{active,pending}.json`, retained snapshots and `docker compose` logs for project `which-way-release`. Never dump `.env.release` or the Docker auth config into CI logs. A pending journal blocks subsequent SSH deployments. After diagnosing an interrupted run, use `sudo /usr/local/sbin/which-way-release recover`. If unrelated external checks are failing, recovery can start the old pair and retain the journal until the complete acceptance passes. [Manual rollback and retention](ROLLBACK.md)

Update the installed deployer and forced command only from a separately reviewed checkout with an administrator. The runtime deployer executes only its installed entry point on the host. The checkpoint implementation from the previous release runs in its existing backend image with explicit mounts. Changes to the data implementation require a root-recorded compatibility decision before same-volume cutover.
