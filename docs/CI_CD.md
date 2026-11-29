# WW-11 CI/CD and server provisioning

GitHub Actions checks pull requests and updates to protected `main`. Releases validate an exact first-parent main SHA, publish two Linux AMD64 images, and verify their digests and OCI identity. Publish-only records the pair. A second manual dispatch deploys that pair. The VPS rechecks private Git history and image identity before changing service.

## Before provisioning

- Use `vmi3780005`, the existing Ubuntu 24.04 host with Docker Engine/Compose, Python 3, Git, OpenSSH and sudo. Keep `which-way-release`, its default project bridge, the Operator credential file and the existing Cloudflare route. Each storage generation contains a private volume and a public volume. The SSH account and the script use only WHICH WAY Docker resources.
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
sudo install -d -o root -g root -m 0755 /usr/local/libexec/which-way
sudo install -o root -g root -m 0644 "$reviewed_checkout/deploy/release_state.py" /usr/local/libexec/which-way/release_state.py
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

For an already registered host, use the [one-time WW-CD-01 migration](#one-time-ww-cd-01-administrator-migration). Reuse the account, key files and sudoers policy.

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

5. **Verify the installed deployer.** The first changed-backend release requires the reviewed WW-CD-01 deployer and checkpoint helper. Check disk capacity and ensure loopback port 12782 is available to the deployer alone. [Installation and migration](#one-time-ww-cd-01-administrator-migration)
6. **Deploy the validated pair.** Dispatch **Release** on `main` again with the same full `revision`, `publish_only=false`, and the reviewed `publication_run_id` and `publication_run_attempt`. This dispatch skips the build and publish jobs. It reads the record for exactly that successful publish-only attempt. A rerun of the publishing workflow does not change the selection. If the artifact is missing or expired, review a new explicit publish-only run before deploying. Retention is 30 days, subject to repository policy. Keep `ENABLE_AUTO_DEPLOY=false`. [Workflow run attempt API](https://docs.github.com/en/rest/actions/workflow-runs#get-a-workflow-run-attempt) · [GitHub CLI artifact download](https://cli.github.com/manual/gh_run_download)
7. **Verify health.** Confirm the active receipt matches the reviewed SHA and both digests. The deployer also checks access guards, resource limits and the configured UGV URL. Recheck local and public health as administrator.

   ~~~bash
   sudo cat /opt/which-way/.ww-release/active.json
   curl --fail --silent --show-error http://127.0.0.1:12781/api/health
   curl --fail --silent --show-error https://whichway.worldarchive.uk/api/health
   ~~~

8. **Enable automatic deployment** by setting `ENABLE_AUTO_DEPLOY=true` after manual acceptance and independent review. Later main updates validate, publish and deploy the verified pair. GitHub serializes production jobs and its default queue can replace an older pending job. [GitHub concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)

## Operation and failure diagnosis

The server snapshots the exact Git Compose and Nginx files, the release metadata, and the previous checkpoint script for archival purposes. Snapshots copy the server environment and resource override and pin the image pair in a generated env overlay. The installed helper is the only checkpoint script executed by routine deployments. The deployer validates the pair, the Compose mounts and resources, and disk headroom before stopping ingress on port 12781 and stopping backend writers.

Storage reuse requires matching backend Git fingerprints, Docker platform and ordered filesystem layer digests, image configuration, and resolved Compose backend settings. The deployer also checks the active backend container's effective environment and process configuration. OCI revision and version labels can differ. A difference or missing evidence selects a fresh pair of host-named volumes restored from a full checkpoint. The candidate initially listens only on host loopback 12782, outside the tunnel, and must pass local acceptance, SQLite and preserved-data checks, and the UGV availability probe. The durable `active.json` update commits the activation. The deployer then restores the standard binding on port 12781 and runs public acceptance. Allow temporary downtime while the writer is stopped and storage is copied.

Candidate acceptance checks checkpointed incident links, forecast identities, immutable job inputs, terminal records, published artifacts, and stored science and Road Clock records. Queued work may advance. An interrupted running job may complete its sealed publication or fail with `job_interrupted`. A newly completed job may advance the incident's forecast pointer. Existing live scenario definitions and other private files must retain their content, ownership and modes. The SQLite database bytes can change as long as the preserved records and relationships still validate.

Read release job output and use an administrator session to inspect `/opt/which-way/.ww-release/{active,pending}.json` and the project logs. Keep release env and Docker credential contents out of logs. An authorized deployment request recovers any pending transaction under the deployment lock. An administrator can also run `sudo /usr/local/sbin/which-way-release recover`. Before commit, recovery restarts the previous image pair and its original volumes, reporting current health separately. After commit, recovery reopens ingress against the committed generation and retries public acceptance. [Rollback and retention](ROLLBACK.md)

## One-time WW-CD-01 administrator migration

Arrange independent review of both scripts and record their SHA-256 values from the exact approved Git revision. Perform this procedure in an existing administrator session after isolated acceptance. Keep automatic deployment disabled during installation. Reserve loopback 12782 for the candidate and verify the Cloudflare tunnel, other proxies and firewall do not forward to it. Leave the UGV listener on 12780 untouched.

Export the two files from the approved Git revision as an ordinary user. The two approved hashes come from the independent review.

~~~bash
stage="$(mktemp -d)"
git show "$approved_revision:deploy/deploy_release.py" > "$stage/deploy_release.py"
git show "$approved_revision:deploy/release_state.py" > "$stage/release_state.py"
sudo bash -s -- "$stage" "$approved_deployer_sha256" "$approved_helper_sha256" <<'INSTALL'
set -euo pipefail
umask 077
control=/opt/which-way/.ww-release
entry=/usr/local/sbin/which-way-release
lib=/usr/local/libexec/which-way
exec 9>>"$control/deploy.lock"
flock -n 9
test -f "$control/active.json"
test ! -L "$control/active.json"
test ! -e "$control/pending.json"
test ! -L "$control/pending.json"
test -z "$(ss -H -ltn 'sport = :12782')"
staged="$(mktemp -d)"
trap 'rm -f -- "$staged/deploy_release.py" "$staged/release_state.py"; rmdir -- "$staged"' EXIT
install -o root -g root -m 0600 "$1/deploy_release.py" "$staged/deploy_release.py"
install -o root -g root -m 0600 "$1/release_state.py" "$staged/release_state.py"
printf '%s  %s\n' "$2" "$staged/deploy_release.py" "$3" "$staged/release_state.py" | sha256sum --check --strict
backup="$(mktemp -d /var/backups/which-way/deployer-install.XXXXXXXX)"
install -o root -g root -m 0700 "$entry" "$backup/which-way-release"
install -o root -g root -m 0600 "$control/active.json" "$backup/active.json"
install -d -o root -g root -m 0755 "$lib"
if test -f "$lib/release_state.py"; then
  install -o root -g root -m 0600 "$lib/release_state.py" "$backup/release_state.py"
fi
install -o root -g root -m 0644 "$staged/release_state.py" "$lib/release_state.py.new"
install -o root -g root -m 0755 "$staged/deploy_release.py" "$entry.new"
mv -f -- "$lib/release_state.py.new" "$lib/release_state.py"
mv -f -- "$entry.new" "$entry"
printf '%s  %s\n' "$2" "$entry" "$3" "$lib/release_state.py" | sha256sum --check --strict
printf 'Previous deployer saved in %s\n' "$backup"
INSTALL
~~~

Verify the forced command still accepts only the existing immutable-pair input with zero sudo arguments. Use `sudo sshd -t`, `sudo visudo -c` and `sudo -l -U whichway-deploy`. Confirm current local and HTTPS health and observe the unchanged active receipt. Existing receipts infer the initial volume identities and need no re-registration. Retain the previous scripts and metadata backup privately.

If installation fails before any WW-CD-01 activation, hold the same lock, confirm `pending.json` is absent and the active receipt matches the installation backup, and atomically reinstall the saved entry point and prior helper if present. After a release uses a new storage generation, recover with the WW-CD-01 version and the journal. The old entry point does not understand generation receipts. Administrators install future helper changes explicitly from independently reviewed files.
