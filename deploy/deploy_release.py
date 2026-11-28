#!/usr/bin/python3 -I
"""Deploy the approved WHICH WAY pair using the existing production volumes."""

import copy
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkdtemp
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


SOURCE = "https://github.com/BohdanBoriak/which-way"
GIT_FETCH_URL = "git@github.com:BohdanBoriak/which-way.git"
BASE = "08e13d31c86b8ef8044f87475ec3d3f5e0d9463b"
ROLES = ("backend", "frontend")
REPOS = {role: f"ghcr.io/bohdanboriak/which-way-{role}" for role in ROLES}
FILES = ("compose.release.yaml", "deploy/nginx/frontend.release.conf", "deploy/release_state.py")
SHA = r"[0-9a-f]{40}"
DIGEST = r"sha256:[0-9a-f]{64}"
VERSION = r"v[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}"
REQUEST = re.compile(rf"deploy ({SHA}) ({VERSION}) ({DIGEST}) ({DIGEST})")


class DeploymentError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise DeploymentError(message)


def run(*args, capture=False, timeout=600, env=None):
    result = subprocess.run(args, check=True, stdout=subprocess.PIPE if capture else None, timeout=timeout, env=env)
    return result.stdout


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)
    if os.name == "posix":
        descriptor = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def read_json(path):
    return json.loads(path.read_bytes())


def image_info(ref):
    return json.loads(run("docker", "image", "inspect", ref, capture=True))[0]


def git_fetch_environment(config):
    key = config / "github_deploy_ed25519"
    hosts = config / "github_known_hosts"
    for credential, allowed in ((key, 0o600), (hosts, 0o644)):
        try:
            info = credential.lstat()
        except FileNotFoundError as error:
            raise DeploymentError(f"Missing GitHub SSH file: {credential}") from error
        mode = stat.S_IMODE(info.st_mode)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_size > 0
                and mode & 0o400 and not mode & ~allowed,
                f"Insecure GitHub SSH file: {credential}. Check ownership, file type and permissions.")

    ssh = shlex.join((
        "/usr/bin/ssh", "-F", "/dev/null", "-i", str(key),
        "-o", f"UserKnownHostsFile={hosts}", "-o", "GlobalKnownHostsFile=/dev/null",
        "-o", "IdentityAgent=none", "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", "PreferredAuthentications=publickey", "-o", "ConnectTimeout=15",
    ))
    return {**os.environ, "GIT_SSH_COMMAND": ssh, "GIT_SSH_VARIANT": "ssh", "GIT_TERMINAL_PROMPT": "0"}


def resource_limits(service):
    limits = service.get("deploy", {}).get("resources", {}).get("limits", {})
    return (
        round(float(service.get("cpus") or limits.get("cpus") or 0) * 1_000_000_000),
        int(service.get("mem_limit") or limits.get("memory") or 0),
        int(service.get("pids_limit") or limits.get("pids") or 0),
    )


def without_resources(config):
    result = copy.deepcopy(config)
    for service in result["services"].values():
        for key in ("cpus", "mem_limit", "mem_reservation", "pids_limit"):
            service.pop(key, None)
        if "deploy" in service:
            deploy = service["deploy"]
            deploy.pop("resources", None)
            if deploy.get("placement") == {}:
                del deploy["placement"]
            if not service["deploy"]:
                del service["deploy"]
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


HTTP = build_opener(ProxyHandler({}), NoRedirect)
HTTP.addheaders = [("User-Agent", "WhichWay-Release-Healthcheck/1.0")]


def check_http(url, expected, health=False):
    try:
        response = HTTP.open(url, timeout=8)
    except HTTPError as error:
        response = error
    with response:
        require(response.status == expected, f"HTTP check failed for {url}: expected {expected}, got {response.status}")
        if health:
            payload = json.loads(response.read(4096))
            require(isinstance(payload, dict) and payload.get("status") == "ok", f"Unhealthy response from {url}")


@dataclass(frozen=True)
class Site:
    app: Path
    config: Path
    backups: Path
    project: str
    port: int
    public: str
    ugv: str

    @property
    def control(self):
        return self.app / ".ww-release"


class Deployment:
    def __init__(self, site):
        self.site = site
        self.active = site.control / "active.json"
        self.pending = site.control / "pending.json"
        self.releases = site.control / "releases"
        self.git_dir = site.control / "main.git"

    def git(self, *args, env=None):
        return run("git", f"--git-dir={self.git_dir}", *args, capture=True, env=env)

    def check_main(self, revision):
        require(re.fullmatch(SHA, revision), "Expected a full Git revision.")
        self.git("fetch", "--no-tags", GIT_FETCH_URL, "+refs/heads/main:refs/remotes/origin/main",
                 env=git_fetch_environment(self.site.config))
        history = self.git("log", "--first-parent", "--format=%H", "refs/remotes/origin/main").decode().splitlines()
        require(revision in history, "The requested revision is outside the approved main history.")

    def receipt(self, release):
        return read_json(release / "receipt.json")

    def snapshot(self, revision, version, refs, ids, *, was_local=False):
        self.releases.mkdir(exist_ok=True)
        release = Path(mkdtemp(prefix=f"{revision}-", dir=self.releases))
        for filename in FILES:
            target = release / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.git("show", f"{revision}:{filename}"))
        shutil.copy2(self.site.app / ".env.release", release / "release.env")
        shutil.copy2(self.site.config / "compose.resources.yaml", release / "compose.resources.yaml")
        self.save_images(release, revision, version, refs, ids, was_local)
        return release

    def save_images(self, release, revision, version, refs, ids, was_local=False):
        require(re.fullmatch(SHA, revision) and re.fullmatch(VERSION, version), "Invalid release identity.")
        (release / "images.env").write_text(
            f"WHICH_WAY_RELEASE_REVISION={revision}\nWHICH_WAY_RELEASE_VERSION={version}\n"
            + "".join(f"WHICH_WAY_{role.upper()}_IMAGE={refs[role]}\n" for role in ROLES),
            encoding="utf-8",
        )
        write_json(release / "receipt.json", {
            "revision": revision, "version": version, "images": refs, "image_ids": ids, "was_local": was_local,
            # Gate code, entrypoint and dependency changes that could affect persisted data.
            "data_implementation": [self.git("rev-parse", f"{revision}:backend/{name}").decode().strip()
                                    for name in ("app", "Dockerfile", "pyproject.toml", "requirements.lock")],
        })

    def compose(self, release, *args, capture=False, overlay=True, registered=True):
        return run(
            "docker", "compose", "--project-name", self.site.project, "--project-directory", str(release),
            "--env-file", str(release / ("release.env" if registered else ".env.release")),
            *(("--env-file", str(release / "images.env")) if registered else ()),
            "-f", str(release / "compose.release.yaml"),
            *(("-f", str(release / "compose.resources.yaml" if registered else self.site.config / "compose.resources.yaml"))
              if overlay else ()),
            *args, capture=capture,
        )

    def configuration(self, release):
        base = json.loads(self.compose(release, "config", "--format", "json", capture=True, overlay=False))
        full = json.loads(self.compose(release, "config", "--format", "json", capture=True))
        require(without_resources(base) == without_resources(full), "The resource override changes non-resource settings.")
        services = full["services"]
        require(set(services) == set(ROLES), "Expected exactly the two WHICH WAY services.")
        require(full.get("name") == self.site.project, "Unexpected Compose project.")
        for volume in ("private_storage", "public_artifacts"):
            entry = full.get("volumes", {}).get(volume, {})
            require(entry.get("name") == f"{self.site.project}_{volume}" and not entry.get("external"),
                    f"Unexpected volume for {volume}.")
        frontend, backend = services["frontend"], services["backend"]
        require(not backend.get("ports") and backend.get("read_only") is True, "Backend isolation failed.")
        require(not any(svc.get("privileged") or svc.get("network_mode") for svc in services.values()),
                "Unexpected privileged container or external network mode.")
        require(all(set(svc.get("networks", {})) == {"default"} for svc in services.values())
                and set(full.get("networks", {})) == {"default"}
                and full["networks"]["default"].get("name") == f"{self.site.project}_default"
                and not full["networks"]["default"].get("external"), "Unexpected project network.")
        ports = frontend.get("ports", [])
        require(len(ports) == 1 and ports[0].get("host_ip") == "127.0.0.1"
                and str(ports[0].get("published")) == str(self.site.port) and ports[0].get("target") == 80
                and ports[0].get("protocol") == "tcp", "Unexpected frontend port.")
        expected = {
            "backend": {
                "/var/lib/which-way/private": ("volume", "private_storage", False),
                "/var/lib/which-way/artifacts": ("volume", "public_artifacts", False),
            },
            "frontend": {
                "/srv/which-way/artifacts": ("volume", "public_artifacts", True),
                "/etc/nginx/conf.d/default.conf": ("bind", str(release / FILES[1]), True),
            },
        }
        for role, svc in services.items():
            mounts = {m["target"]: (m["type"], m["source"], m.get("read_only", False)) for m in svc.get("volumes", [])}
            require(mounts == expected[role], f"Unexpected {role} mounts.")
            require(svc.get("image") == self.receipt(release)["images"][role], f"Unexpected {role} image.")
            cpu, memory, pids = resource_limits(svc)
            require(cpu > 0 and memory > 0 and pids >= 0, f"Missing positive {role} CPU or memory limit.")
        require(backend["environment"].get("WHICH_WAY_EVACUATION_PREVIEW") == "1"
                and backend["environment"].get("WHICH_WAY_ROUTING_MARGIN_S") == "60", "Unexpected demonstration settings.")
        credential = self.site.config / "operator.htpasswd"
        require(Path(full["secrets"]["operator_htpasswd"]["file"]) == credential and credential.is_file(),
                "Unexpected operator credential path.")
        return services

    def containers(self, release, registered=True):
        containers = {}
        for role in ROLES:
            identifiers = self.compose(release, "ps", "--quiet", role, capture=True, registered=registered).decode().split()
            require(len(identifiers) == 1, f"Expected one running {role} container.")
            containers[role] = json.loads(run("docker", "container", "inspect", identifiers[0], capture=True))[0]
        return containers

    def verify_images(self, release):
        receipt = self.receipt(release)
        for role in ROLES:
            ref = receipt["images"][role]
            info = image_info(ref)
            require(info["Id"] == receipt["image_ids"][role], f"The retained {role} ID changed.")
            if not receipt["was_local"]:
                self.verify_oci(info, role, ref, receipt["revision"], receipt["version"])

    def verify_oci(self, info, role, ref, revision, version):
        labels = info["Config"].get("Labels") or {}
        require(re.fullmatch(re.escape(REPOS[role]) + "@" + DIGEST, ref)
                and ref in (info.get("RepoDigests") or []) and re.fullmatch(DIGEST, info["Id"])
                and info["Os"] == "linux" and info["Architecture"] == "amd64"
                and labels.get("org.opencontainers.image.source") == SOURCE
                and labels.get("org.opencontainers.image.revision") == revision
                and labels.get("org.opencontainers.image.version") == version,
                f"{role} image digest, platform or OCI identity does not match the approved pair.")

    def accept(self, release, containers=None):
        services = self.configuration(release)
        containers = self.containers(release) if containers is None else containers
        ids = self.receipt(release)["image_ids"]
        for role, container in containers.items():
            require(container["Image"] == ids[role] and container["State"]["Health"]["Status"] == "healthy",
                    f"{role} is not healthy on the approved image.")
            host = container["HostConfig"]
            ports = {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(self.site.port)}]} if role == "frontend" else {}
            require((host.get("PortBindings") or {}) == ports, f"Unexpected live {role} port binding.")
            require(host.get("ReadonlyRootfs") is True or role == "frontend", "Live backend root filesystem is writable.")
            cpu, memory, pids = resource_limits(services[role])
            actual_cpu = host.get("NanoCpus") or (
                round(host["CpuQuota"] * 1_000_000_000 / (host.get("CpuPeriod") or 100_000))
                if host.get("CpuQuota", 0) > 0 else 0
            )
            require(actual_cpu == cpu and host.get("Memory") == memory and (not pids or host.get("PidsLimit") == pids),
                    f"Live {role} resource limits do not match the release.")
            mounts = {m["Destination"]: m for m in container["Mounts"]}
            expected_volumes = {"private_storage": "/var/lib/which-way/private", "public_artifacts": "/var/lib/which-way/artifacts"}
            if role == "frontend":
                expected_volumes = {"public_artifacts": "/srv/which-way/artifacts"}
                require("/var/lib/which-way/private" not in mounts, "Frontend has a private mount.")
                nginx = mounts["/etc/nginx/conf.d/default.conf"]
                require(nginx["Type"] == "bind" and not nginx["RW"], "Nginx config is not a read-only bind.")
                if os.name == "posix":
                    expected_path = self.site.app / FILES[1] if self.receipt(release)["was_local"] and Path(nginx["Source"]) == self.site.app / FILES[1] else release / FILES[1]
                    require(Path(nginx["Source"]) == expected_path
                            and expected_path.read_bytes() == (release / FILES[1]).read_bytes(),
                            "Live Nginx bind does not match the release.")
            for name, target in expected_volumes.items():
                mount = mounts.get(target, {})
                require(mount.get("Type") == "volume" and mount.get("Name") == f"{self.site.project}_{name}"
                        and mount.get("RW") == (role == "backend"), f"Unexpected live mount at {target}.")

        local = f"http://127.0.0.1:{self.site.port}"
        for attempt in range(6):
            try:
                check_http(local + "/api/health", 200, health=True)
                check_http(self.site.public + "/api/health", 200, health=True)
                for path, status in (
                    ("/api/scenarios", 200), ("/operator", 401), ("/citizen", 200),
                    ("/private/incidents.sqlite3", 404), ("/data/private/incidents.sqlite3", 404),
                    ("/data/.staging/test/manifest.json", 404),
                ):
                    check_http(self.site.public + path, status)
                check_http(self.site.ugv, 200)
                return
            except (DeploymentError, OSError, ValueError, URLError) as error:
                if attempt == 5:
                    raise DeploymentError(f"Release HTTP acceptance failed: {error}") from error
                time.sleep(2)

    def register(self):
        require(not self.active.exists() and not self.pending.exists(), "Deployment state is already registered.")
        self.check_main(BASE)
        require(run("git", "-C", str(self.site.app), "rev-parse", "HEAD", capture=True).decode().strip() == BASE,
                "Current checkout does not match the expected local-image baseline.")
        for filename in FILES:
            require((self.site.app / filename).read_bytes() == self.git("show", f"{BASE}:{filename}"),
                    f"Running baseline source differs at {filename}. Review before registering.")
        containers = self.containers(self.site.app, registered=False)
        ids = {role: containers[role]["Image"] for role in ROLES}
        refs = {role: f"which-way-local/{role}:registered-{BASE}" for role in ROLES}
        for role in ROLES:
            require(re.fullmatch(DIGEST, ids[role]), f"Unexpected {role} image ID.")
            info = image_info(ids[role])
            labels = info["Config"].get("Labels") or {}
            require(labels.get("org.opencontainers.image.revision") in (None, "", "unapproved", BASE),
                    f"{role} labels name a different revision.")
            run("docker", "image", "tag", ids[role], refs[role])
        release = self.snapshot(BASE, "v0.1.0", refs, ids, was_local=True)
        self.accept(release, containers)
        write_json(self.active, {"current": release.name, "previous": None})
        print(f"Registered the live baseline at {release.name}.", flush=True)

    def deploy(self, revision, version, backend, frontend):
        require(not self.pending.exists(), "A deployment is unfinished. Ask the host administrator to recover it.")
        state = read_json(self.active)
        current = self.releases / state["current"]
        previous = self.receipt(current)
        self.check_main(revision)
        self.git("merge-base", "--is-ancestor", previous["revision"], revision)
        refs = {role: f"{REPOS[role]}@{digest}" for role, digest in zip(ROLES, (backend, frontend), strict=True)}
        if previous["revision"] == revision:
            require(previous["images"] == refs and previous["version"] == version, "This revision is already registered with another image pair or version.")
            self.verify_images(current)
            self.accept(current)
            print(f"Release {revision} is already active and healthy.", flush=True)
            return
        ids = {}
        for role, ref in refs.items():
            run("docker", "pull", "--platform", "linux/amd64", ref)
            info = image_info(ref)
            self.verify_oci(info, role, ref, revision, version)
            ids[role] = info["Id"]
        candidate = self.snapshot(revision, version, refs, ids)
        self.switch(state, candidate)

    def checkpoint(self, current):
        checkpoint = Path(mkdtemp(prefix="pre-" + current.name + "-", dir=self.site.backups))
        for filename in (*FILES, "release.env", "compose.resources.yaml", "images.env", "receipt.json"):
            target = checkpoint / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(current / filename, target)
        state = checkpoint / "db-state"
        state.mkdir()
        for operation in ("backup", "verify"):
            suffix = ":ro" if operation == "verify" else ""
            self.compose(current, "run", "--rm", "--no-deps", "--pull", "never", "--user", "0",
                         "-v", f"{current / FILES[2]}:/ops/release_state.py:ro", "-v", f"{state}:/backup{suffix}",
                         "backend", "python", "/ops/release_state.py", operation)
        print(f"Checkpoint verified at {checkpoint}.", flush=True)

    def start(self, release):
        self.verify_images(release)
        self.compose(release, "up", "--no-build", "--pull", "never", "--detach", "--wait", "--wait-timeout", "90")
        self.accept(release)

    def switch(self, state, candidate):
        require(not self.pending.exists(), "A deployment is unfinished. Recover it first.")
        current = self.releases / state["current"]
        old, new = self.receipt(current), self.receipt(candidate)
        policy = self.site.config / "rollback-compatible"
        approved = policy.read_text().splitlines() if policy.is_file() else []
        pair = f"{old['revision']} {new['revision']}"
        reverse = f"{new['revision']} {old['revision']}"
        require(old["data_implementation"] == new["data_implementation"] or pair in approved or reverse in approved,
                "Data compatibility is unconfirmed. Preserve service and review both directions or use fresh-volume recovery.")
        self.configuration(candidate)
        self.verify_images(candidate)
        self.verify_images(current)
        self.accept(current)
        write_json(self.pending, {"state": state, "candidate": candidate.name})
        try:
            self.compose(current, "stop", "frontend")
            self.compose(current, "stop", "backend")
            self.checkpoint(current)
            self.start(candidate)
            write_json(self.active, {"current": candidate.name, "previous": current.name})
        except Exception as error:
            print(f"Candidate rejected. Restoring the previous pair: {error}", file=sys.stderr, flush=True)
            self.recover()
            raise DeploymentError("Deployment failed. The previous release passed acceptance.") from error
        self.pending.unlink()
        print(f"Active release: {self.receipt(candidate)}", flush=True)

    def recover(self):
        require(self.pending.is_file(), "No interrupted deployment requires recovery.")
        journal = read_json(self.pending)
        current = self.releases / journal["state"]["current"]
        self.verify_images(current)
        self.compose(current, "stop", "frontend")
        self.compose(current, "stop", "backend")
        self.start(current)
        write_json(self.active, journal["state"])
        self.pending.unlink()
        print(f"Recovered previous release {current.name}.", flush=True)

    def rollback(self):
        state = read_json(self.active)
        require(state["previous"], "There is no previous release to roll back to.")
        self.switch(state, self.releases / state["previous"])


def production_site():
    config = Path("/etc/which-way")
    app = Path("/opt/which-way")
    backups = Path("/var/backups/which-way")
    for path in (app, app / ".ww-release", config, config / "docker", backups):
        mode = path.lstat()
        require(stat.S_ISDIR(mode.st_mode) and mode.st_uid == 0 and not mode.st_mode & 0o022,
                f"Deployment directory must be root-controlled: {path}")
    for path in (app / ".env.release", config / "compose.resources.yaml", config / "ugv-health-url"):
        mode = path.lstat()
        require(stat.S_ISREG(mode.st_mode) and mode.st_uid == 0 and not mode.st_mode & 0o077,
                f"Deployment settings must be private root-owned files: {path}")
    ugv = (config / "ugv-health-url").read_text().strip()
    url = urlsplit(ugv)
    require(url.scheme == "https" and url.hostname and not url.username and not url.password
            and not url.query and not url.fragment and url.hostname != "whichway.worldarchive.uk"
            and re.fullmatch(r"https://[A-Za-z0-9.:-]+(?:/[A-Za-z0-9/_%.-]*)?", ugv),
            "Configure a separate HTTPS UGV health URL without credentials or query parameters.")
    return Site(app, config, backups,
                "which-way-release", 12781, "https://whichway.worldarchive.uk", ugv)


def main():
    import fcntl

    require(os.geteuid() == 0, "The release entry point must run as root.")
    os.umask(0o077)
    home = "/root"
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME=home, LC_ALL="C.UTF-8",
                      DOCKER_CONFIG="/etc/which-way/docker", DOCKER_HOST="unix:///var/run/docker.sock", GIT_CONFIG_NOSYSTEM="1",
                      GIT_CONFIG_GLOBAL="/dev/null", GIT_TERMINAL_PROMPT="0")
    os.chdir("/")
    actions = ("register", "rollback", "recover")
    request = None
    action = sys.argv[1:]
    if not action:
        line = sys.stdin.buffer.readline(257)
        request = REQUEST.fullmatch(line.decode("ascii").removesuffix("\n"))
        require(request is not None and line.endswith(b"\n"), "Invalid deployment request.")
    else:
        require(len(action) == 1 and action[0] in actions, "Unsupported administration operation.")
    deployment = Deployment(production_site())
    with (deployment.site.control / "deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if request:
            deployment.deploy(*request.groups())
        else:
            {"register": deployment.register, "rollback": deployment.rollback, "recover": deployment.recover}[action[0]]()


if __name__ == "__main__":
    try:
        main()
    except (DeploymentError, subprocess.SubprocessError, OSError, ValueError) as failure:
        sys.exit(f"Release operation failed: {failure}")
