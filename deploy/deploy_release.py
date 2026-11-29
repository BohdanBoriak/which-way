#!/usr/bin/python3 -I
"""Deploy an approved WHICH WAY image pair with an isolated data cutover."""

import copy
import json
import os
import re
import shlex
import shutil
import socket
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
from uuid import uuid4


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
VOLUMES = ("private_storage", "public_artifacts")
DATA_PATHS = ("/var/lib/which-way/private", "/var/lib/which-way/artifacts")
GENERATION = r"[0-9a-f]{32}"
GENERATION_LABEL = "uk.worldarchive.whichway.storage-generation"
PROJECT_LABEL = "uk.worldarchive.whichway.project"
MIN_FREE_RESERVE = 256 * 1024 * 1024
PHASES = {"prepared", "ingress_stopped", "writers_stopped", "checkpoint_verified", "volumes_allocated",
          "copy_verified", "candidate_starting", "candidate_accepted", "activation_committed", "ingress_verified"}
HTTP_CHECKS = (
    ("/api/scenarios", 200), ("/operator", 401), ("/citizen", 200),
    ("/private/incidents.sqlite3", 404), ("/data/private/incidents.sqlite3", 404),
    ("/data/.staging/test/manifest.json", 404),
)
RELEASE_LABELS = {"org.opencontainers.image.revision", "org.opencontainers.image.version"}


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
    sync_directory(path.parent)


def sync_directory(path):
    if os.name == "posix":
        descriptor = os.open(path, os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def sync_tree_metadata(root):
    for directory, _, filenames in os.walk(root, topdown=False):
        path = Path(directory)
        for filename in filenames:
            with (path / filename).open("r+b") as file:
                os.fsync(file.fileno())
        sync_directory(path)
    sync_directory(root.parent)


def read_json(path):
    return json.loads(path.read_bytes())


def same_implementation(old, new):
    def fingerprint(receipt):
        values = receipt.get("data_implementation")
        if isinstance(values, list) and len(values) == 4 and all(isinstance(x, str) and re.fullmatch(SHA, x) for x in values):
            return values
        return None

    previous = fingerprint(old)
    return previous is not None and previous == fingerprint(new)


def without_release_labels(config):
    result = dict(config)
    for field in ("labels", "Labels"):
        if field in result and (result[field] is None or isinstance(result[field], dict)):
            labels = {key: value for key, value in (result[field] or {}).items() if key not in RELEASE_LABELS}
            if labels:
                result[field] = labels
            else:
                del result[field]
    return result


def image_runtime(image):
    root = image.get("RootFS")
    config = image.get("Config")
    platform = (image.get("Os"), image.get("Architecture"), image.get("Variant"))
    if not isinstance(root, dict) or root.get("Type") != "layers" or not isinstance(config, dict):
        return None
    layers = root.get("Layers")
    if not isinstance(layers, list) or not layers or not all(
        isinstance(layer, str) and re.fullmatch(DIGEST, layer) for layer in layers
    ) or not all(isinstance(value, str) and value for value in platform[:2]):
        return None
    return platform, layers, without_release_labels(config)


def runtime_service(service):
    return without_release_labels({key: value for key, value in service.items() if key not in ("image", "build")})


def process_configuration(config):
    values = config.get("Env") or []
    if not isinstance(values, list) or any(not isinstance(value, str) or "=" not in value for value in values):
        return None
    environment = dict(value.split("=", 1) for value in values)
    if len(environment) != len(values):
        return None
    return {
        "env": environment, "entrypoint": config.get("Entrypoint") or [], "command": config.get("Cmd") or [],
        "user": config.get("User") or "", "working_dir": config.get("WorkingDir") or "",
    }


def equivalent_backend(old_image, new_image, old_service, new_service, active_container):
    runtime = image_runtime(old_image)
    if runtime is None or runtime != image_runtime(new_image) or runtime_service(old_service) != runtime_service(new_service):
        return False
    active = active_container.get("Config")
    expected = process_configuration(old_image["Config"])
    overrides = old_service.get("environment") or {}
    if not isinstance(active, dict) or expected is None or not isinstance(overrides, dict) or any(
        not isinstance(value, str) for value in overrides.values()
    ):
        return False
    expected["env"].update(overrides)
    entrypoint, command = (old_service.get(field) for field in ("entrypoint", "command"))
    if entrypoint is not None:
        expected["entrypoint"] = entrypoint
        expected["command"] = []
    if command is not None:
        expected["command"] = command
    for field in ("user", "working_dir"):
        if field in old_service:
            expected[field] = old_service[field]
    return expected == process_configuration(active)


def storage_names(project, generation):
    require(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project), "Invalid Compose project identity.")
    if generation is None:
        return {key: f"{project}_{key}" for key in VOLUMES}
    require(isinstance(generation, str) and re.fullmatch(GENERATION, generation), "Invalid storage generation identity.")
    return {key: f"{project}-wwg-{generation}-{key}" for key in VOLUMES}


def volume_metadata(info, names, generation, project):
    require(info["Name"] in names.values() and info["Driver"] == "local" and info["Scope"] == "local"
            and not info.get("Options"), "Unexpected storage volume driver, options or identity.")
    labels = info.get("Labels") or {}
    if generation is None:
        key = next(key for key, value in names.items() if value == info["Name"])
        require(labels.get("com.docker.compose.project") == project and labels.get("com.docker.compose.volume") == key,
                "Legacy volume is not owned by the expected Compose project.")
    else:
        require(labels.get(PROJECT_LABEL) == project and labels.get(GENERATION_LABEL) == generation,
                "Unexpected storage generation ownership.")


def check_headroom(estimate, backup, clone):
    requirements = {}

    def add(device, free, need):
        previous_free, previous_need = requirements.get(device, (free, 0))
        requirements[device] = (min(previous_free, free), previous_need + need)

    # Scratch can require a second database while replaying a retained SQLite journal.
    add(backup["device"], backup["free"], sum(estimate["sizes"]) + estimate["database"])
    for size, filesystem in zip(estimate["sizes"], estimate["filesystems"], strict=True):
        add(filesystem["device"], filesystem["free"], size if clone else 0)
    for free, need in requirements.values():
        reserve = max(MIN_FREE_RESERVE, need // 5)
        require(free >= need + reserve, f"Insufficient storage headroom (need {need + reserve:,} bytes, available {free:,}).")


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
    state_helper: Path = Path(__file__).with_name("release_state.py").resolve()
    candidate_port: int = 12782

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

    def generation(self, release):
        receipt = self.receipt(release)
        storage = receipt.get("storage")
        if "storage" not in receipt:
            return None, storage_names(self.site.project, None)
        require(isinstance(storage, dict) and set(storage) == {"generation", "volumes"}, "Invalid release storage receipt.")
        names = storage_names(self.site.project, storage["generation"])
        require(storage["volumes"] == names, "Unexpected persistent volume names in release receipt.")
        return storage["generation"], names

    def set_generation(self, release, generation):
        names = storage_names(self.site.project, generation)
        write_json(release / "receipt.json", {**self.receipt(release), "storage": {"generation": generation, "volumes": names}})
        if generation is not None:
            write_json(release / "compose.storage.json", {
                "volumes": {key: {"name": name, "external": True} for key, name in names.items()},
            })

    def verify_volumes(self, release):
        generation, names = self.generation(release)
        for name in names.values():
            volumes = json.loads(run("docker", "volume", "inspect", name, capture=True))
            require(len(volumes) == 1 and volumes[0]["Name"] == name, "Unexpected Docker volume inspection result.")
            volume_metadata(volumes[0], names, generation, self.site.project)

    def allocate_volumes(self, release):
        generation, names = self.generation(release)
        require(generation is not None, "Cannot allocate legacy storage.")
        for name in names.values():
            existing = run("docker", "volume", "ls", "--filter", f"name={name}", "--format", "{{.Name}}",
                           capture=True).decode().splitlines()
            require(name not in existing, "A generated volume already exists.")
            run("docker", "volume", "create", "--driver", "local", "--label", f"{PROJECT_LABEL}={self.site.project}",
                "--label", f"{GENERATION_LABEL}={generation}", name)
        self.verify_volumes(release)

    def assert_no_writers(self, release):
        _, names = self.generation(release)
        for name in names.values():
            running = run("docker", "ps", "--filter", f"volume={name}", "--quiet", capture=True)
            require(not running.strip(), "A container still has a persistent volume mounted. Copy refused.")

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

    def compose(self, release, *args, capture=False, overlay=True, registered=True, isolated=False):
        generation = self.generation(release)[0] if registered else None
        # The host owns this loopback-only port, which is outside its public tunnel.
        environment = {**os.environ, "WHICH_WAY_FRONTEND_PORT": str(self.site.candidate_port)} if isolated else None
        return run(
            "docker", "compose", "--project-name", self.site.project, "--project-directory", str(release),
            "--env-file", str(release / ("release.env" if registered else ".env.release")),
            *(("--env-file", str(release / "images.env")) if registered else ()),
            "-f", str(release / "compose.release.yaml"),
            *(("-f", str(release / "compose.storage.json")) if generation is not None else ()),
            *(("-f", str(release / "compose.resources.yaml" if registered else self.site.config / "compose.resources.yaml"))
              if overlay else ()),
            *args, capture=capture, env=environment,
        )

    def configuration(self, release, *, isolated=False):
        base = json.loads(self.compose(release, "config", "--format", "json", capture=True, overlay=False, isolated=isolated))
        full = json.loads(self.compose(release, "config", "--format", "json", capture=True, isolated=isolated))
        require(without_resources(base) == without_resources(full), "The resource override changes non-resource settings.")
        services = full["services"]
        require(set(services) == set(ROLES), "Expected exactly the two WHICH WAY services.")
        require(full.get("name") == self.site.project, "Unexpected Compose project.")
        generation, names = self.generation(release)
        require(set(full.get("volumes", {})) == set(names), "Unexpected Compose volume declarations.")
        for key, name in names.items():
            entry = full["volumes"][key]
            require(entry.get("name") == name and bool(entry.get("external")) == (generation is not None)
                    and set(entry) <= {"name", "external"}, f"Unexpected volume for {key}.")
        frontend, backend = services["frontend"], services["backend"]
        require(not backend.get("ports") and backend.get("read_only") is True, "Backend isolation failed.")
        require(not backend.get("user") or backend["user"] == "10001:10001", "Unexpected backend user override.")
        forbidden = ("privileged", "network_mode", "volumes_from", "devices", "device_cgroup_rules", "cap_add",
                     "pid", "ipc", "uts", "userns_mode", "configs", "develop", "post_start", "pre_stop")
        require(not any(svc.get(key) for svc in services.values() for key in forbidden),
                "Unexpected privileged container, hook, mount or host namespace.")
        require(all(set(svc.get("networks", {})) == {"default"} for svc in services.values())
                and set(full.get("networks", {})) == {"default"}
                and full["networks"]["default"].get("name") == f"{self.site.project}_default"
                and not full["networks"]["default"].get("external"), "Unexpected project network.")
        ports = frontend.get("ports", [])
        expected_port = self.site.candidate_port if isolated else self.site.port
        require(not isolated or expected_port not in (self.site.port, 12780), "Invalid candidate loopback port.")
        require(len(ports) == 1 and ports[0].get("host_ip") == "127.0.0.1"
                and str(ports[0].get("published")) == str(expected_port)
                and ports[0].get("target") == 80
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
            specs = svc.get("volumes", [])
            mounts = {m["target"]: (m["type"], m["source"], m.get("read_only", False)) for m in specs}
            require(len(specs) == len(mounts) and mounts == expected[role], f"Unexpected {role} mounts.")
            require(not any(m.get("volume") for m in specs), f"Unexpected {role} volume mount options.")
            require(svc.get("tmpfs", []) == (["/tmp"] if role == "backend" else []), f"Unexpected {role} tmpfs mounts.")
            require(svc.get("image") == self.receipt(release)["images"][role], f"Unexpected {role} image.")
            cpu, memory, pids = resource_limits(svc)
            require(cpu > 0 and memory > 0 and pids >= 0, f"Missing positive {role} CPU or memory limit.")
        require(backend["environment"].get("WHICH_WAY_EVACUATION_PREVIEW") == "1"
                and backend["environment"].get("WHICH_WAY_ROUTING_MARGIN_S") == "60", "Unexpected demonstration settings.")
        require((backend["environment"].get("WHICH_WAY_PRIVATE_DIR"), backend["environment"].get("WHICH_WAY_PUBLIC_ARTIFACTS_DIR"))
                == DATA_PATHS, "Backend uses unexpected persistent data paths.")
        credential = self.site.config / "operator.htpasswd"
        operator_secrets = frontend.get("secrets")
        require(set(full.get("secrets", {})) == {"operator_htpasswd"}
                and Path(full["secrets"]["operator_htpasswd"]["file"]) == credential and credential.is_file()
                and not backend.get("secrets")
                and operator_secrets in (
                    [{"source": "operator_htpasswd"}],
                    [{"source": "operator_htpasswd", "target": "/run/secrets/operator_htpasswd"}],
                ),
                "Unexpected operator credential path.")
        return services

    def containers(self, release, registered=True, *, all_states=False, allow_missing=False):
        containers = {}
        for role in ROLES:
            identifiers = self.compose(release, "ps", "--quiet", *(("--all",) if all_states else ()), role,
                                       capture=True, registered=registered).decode().split()
            if not identifiers and allow_missing:
                print(f"Active {role} container is absent; validating its registered image and volumes.", flush=True)
                continue
            require(len(identifiers) == 1, f"Expected one registered {role} container.")
            containers[role] = json.loads(run("docker", "container", "inspect", identifiers[0], capture=True))[0]
        return containers

    def verify_images(self, release):
        receipt = self.receipt(release)
        images = {}
        for role in ROLES:
            ref = receipt["images"][role]
            info = image_info(ref)
            require(info["Id"] == receipt["image_ids"][role], f"The retained {role} ID changed.")
            if not receipt["was_local"]:
                self.verify_oci(info, role, ref, receipt["revision"], receipt["version"])
            images[role] = info
        return images

    def verify_oci(self, info, role, ref, revision, version):
        labels = info["Config"].get("Labels") or {}
        require(re.fullmatch(re.escape(REPOS[role]) + "@" + DIGEST, ref)
                and ref in (info.get("RepoDigests") or []) and re.fullmatch(DIGEST, info["Id"])
                and info["Os"] == "linux" and info["Architecture"] == "amd64"
                and labels.get("org.opencontainers.image.source") == SOURCE
                and labels.get("org.opencontainers.image.revision") == revision
                and labels.get("org.opencontainers.image.version") == version,
                f"{role} image digest, platform or OCI identity does not match the approved pair.")

    def verify_containers(self, release, containers, *, healthy=False, isolated=False):
        services = self.configuration(release, isolated=isolated)
        ids = self.receipt(release)["image_ids"]
        _, names = self.generation(release)
        local_port = self.site.candidate_port if isolated else self.site.port
        for role, container in containers.items():
            require(container["Image"] == ids[role], f"{role} is not running the registered image.")
            if healthy:
                require(container["State"].get("Health", {}).get("Status") == "healthy",
                        f"{role} is not healthy on the approved image.")
            host = container["HostConfig"]
            ports = {"80/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(local_port)}]} if role == "frontend" else {}
            bindings = host.get("PortBindings") or {}
            require(bindings == ports, f"Unexpected live {role} port binding.")
            require(not host.get("Privileged") and host.get("NetworkMode") == f"{self.site.project}_default",
                    f"Unexpected live {role} privilege or network.")
            require(host.get("ReadonlyRootfs") is True or role == "frontend", "Live backend root filesystem is writable.")
            require(role == "frontend" or container["Config"].get("User") == "10001:10001",
                    "Live backend user does not match the storage owner.")
            cpu, memory, pids = resource_limits(services[role])
            actual_cpu = host.get("NanoCpus") or (
                round(host["CpuQuota"] * 1_000_000_000 / (host.get("CpuPeriod") or 100_000))
                if host.get("CpuQuota", 0) > 0 else 0
            )
            require(actual_cpu == cpu and host.get("Memory") == memory and (not pids or host.get("PidsLimit") == pids),
                    f"Live {role} resource limits do not match the release.")
            mounts = {m["Destination"]: m for m in container["Mounts"]}
            expected_volumes = dict(zip(VOLUMES, DATA_PATHS, strict=True))
            expected_targets = set(DATA_PATHS)
            if role == "frontend":
                expected_volumes = {"public_artifacts": "/srv/which-way/artifacts"}
                expected_targets = {*expected_volumes.values(), "/etc/nginx/conf.d/default.conf", "/run/secrets/operator_htpasswd"}
                require(mounts.keys() == expected_targets, "Unexpected live frontend mounts.")
                nginx = mounts["/etc/nginx/conf.d/default.conf"]
                require(nginx["Type"] == "bind" and not nginx["RW"], "Nginx config is not a read-only bind.")
                secret = mounts["/run/secrets/operator_htpasswd"]
                require(secret["Type"] == "bind" and not secret["RW"], "Operator secret is not a read-only bind.")
                if os.name == "posix":
                    expected_path = self.site.app / FILES[1] if self.receipt(release)["was_local"] and Path(nginx["Source"]) == self.site.app / FILES[1] else release / FILES[1]
                    require(Path(nginx["Source"]) == expected_path
                            and expected_path.read_bytes() == (release / FILES[1]).read_bytes(),
                            "Live Nginx bind does not match the release.")
                    require(Path(secret["Source"]) == self.site.config / "operator.htpasswd", "Unexpected operator secret mount.")
            require(mounts.keys() == expected_targets, f"Unexpected live {role} mounts.")
            for name, target in expected_volumes.items():
                mount = mounts.get(target, {})
                require(mount.get("Type") == "volume" and mount.get("Name") == names[name]
                        and mount.get("RW") == (role == "backend"), f"Unexpected live mount at {target}.")
        return local_port

    def accept(self, release, containers=None, *, isolated=False):
        containers = self.containers(release) if containers is None else containers
        port = self.verify_containers(release, containers, healthy=True, isolated=isolated)
        local = f"http://127.0.0.1:{port}"
        probe = local if isolated else self.site.public
        for attempt in range(6):
            try:
                check_http(local + "/api/health", 200, health=True)
                if not isolated:
                    check_http(probe + "/api/health", 200, health=True)
                for path, status in HTTP_CHECKS:
                    check_http(probe + path, status)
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
        self.set_generation(release, None)
        self.verify_volumes(release)
        self.accept(release, containers)
        sync_tree_metadata(release)
        write_json(self.active, {"current": release.name, "previous": None})
        print(f"Registered the live baseline at {release.name}.", flush=True)

    def deploy(self, revision, version, backend, frontend):
        state = read_json(self.active)
        current = self.releases / state["current"]
        previous = self.receipt(current)
        self.check_main(revision)
        self.git("merge-base", "--is-ancestor", previous["revision"], revision)
        refs = {role: f"{REPOS[role]}@{digest}" for role, digest in zip(ROLES, (backend, frontend), strict=True)}
        if previous["revision"] == revision:
            require(previous["images"] == refs and previous["version"] == version,
                    "This revision is already registered with another image pair or version.")
        if self.pending.exists():
            self.recover(allow_degraded=previous["revision"] != revision)
        if previous["revision"] == revision:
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

    def state_operation(self, release, operation, checkpoint=None, *, image_release=None):
        args = []
        _, names = self.generation(release)
        if operation != "verify":
            self.verify_volumes(release)
            for key, target in zip(VOLUMES, DATA_PATHS, strict=True):
                readonly = "" if operation == "restore" else ",readonly"
                args.extend(("--mount", f"type=volume,source={names[key]},target={target},volume-nocopy{readonly}"))
        if checkpoint is not None:
            readonly = "" if operation == "backup" else ",readonly"
            args.extend(("--mount", f"type=bind,source={checkpoint},target=/backup{readonly}"))
        image_id = self.receipt(image_release or release)["image_ids"]["backend"]
        helper = self.site.state_helper
        capabilities = ("DAC_OVERRIDE", "CHOWN", "FOWNER", "FSETID") if operation in ("backup", "restore") else ("DAC_OVERRIDE",)
        cpu, memory, pids = resource_limits(self.configuration(release)["backend"])
        return run(
            "docker", "run", "--rm", "--name", f"{self.site.project}-state-helper",
            "--label", f"{PROJECT_LABEL}={self.site.project}", "--pull", "never", "--network", "none", "--read-only",
            "--security-opt", "no-new-privileges", "--no-healthcheck", "--user", "0:0", "--cap-drop", "ALL",
            *(item for cap in capabilities for item in ("--cap-add", cap)),
            "--cpus", str(cpu / 1_000_000_000), "--memory", str(memory),
            *(("--pids-limit", str(pids)) if pids else ()),
            "--mount", f"type=bind,source={helper},target=/ops/release_state.py,readonly",
            *args, "--entrypoint", "python", image_id, "-B", "/ops/release_state.py", operation,
            capture=operation == "estimate",
        )

    def stop_state_helper(self):
        name = f"{self.site.project}-state-helper"
        containers = run("docker", "container", "ls", "--all", "--quiet", "--filter", f"name=^/{name}$",
                         "--filter", f"label={PROJECT_LABEL}={self.site.project}", capture=True).decode().split()
        if containers:
            require(len(containers) == 1, "Unexpected checkpoint helper containers.")
            run("docker", "container", "rm", "--force", containers[0])

    def check_disk(self, current, clone):
        estimate = json.loads(self.state_operation(current, "estimate"))
        backup = {"device": self.site.backups.stat().st_dev, "free": shutil.disk_usage(self.site.backups).free}
        check_headroom(estimate, backup, clone)

    def checkpoint(self, current):
        checkpoint = Path(mkdtemp(prefix="pre-" + current.name + "-", dir=self.site.backups))
        for filename in (*FILES, "release.env", "compose.resources.yaml", "images.env", "receipt.json"):
            target = checkpoint / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(current / filename, target)
        generation, names = self.generation(current)
        write_json(checkpoint / "receipt.json", {
            **self.receipt(current), "storage": {"generation": generation, "volumes": names},
        })
        if generation is not None:
            shutil.copy2(current / "compose.storage.json", checkpoint / "compose.storage.json")
        sync_tree_metadata(checkpoint)
        state = checkpoint / "db-state"
        state.mkdir()
        self.state_operation(current, "backup", state)
        self.state_operation(current, "verify", state)
        # The helper already synced state contents inside the container.
        for directory in (state, checkpoint):
            sync_directory(directory)
        print(f"Checkpoint verified at {checkpoint}.", flush=True)
        return state

    def start(self, release, *, isolated=False):
        self.configuration(release, isolated=isolated)
        self.verify_images(release)
        self.verify_volumes(release)
        self.compose(release, "up", "--no-build", "--pull", "never", "--detach", "--wait", "--wait-timeout", "90", isolated=isolated)
        self.accept(release, isolated=isolated)

    def stop(self, release, role):
        self.compose(release, "stop", role)

    def phase(self, journal, phase, **details):
        journal.update(phase=phase, **details)
        write_json(self.pending, journal)
        print(f"Deployment phase: {phase}.", flush=True)

    def clear_pending(self):
        self.pending.unlink()
        sync_directory(self.pending.parent)

    def switch(self, state, candidate, *, reuse_only=False):
        require(not self.pending.exists(), "A deployment is unfinished. Recover it first.")
        require(read_json(self.active) == state, "Active release changed before preparing the candidate.")
        current = self.releases / state["current"]
        require(current != candidate, "Candidate must be a different release snapshot.")
        old, new = self.receipt(current), self.receipt(candidate)
        services = self.configuration(candidate)
        previous_services = self.configuration(current)
        require(all(resource_limits(services[role]) == resource_limits(previous_services[role]) for role in ROLES),
                "The candidate changes effective application resource limits.")
        isolated = self.configuration(candidate, isolated=True)
        require(runtime_service(services["backend"]) == runtime_service(isolated["backend"]),
                "The backend configuration differs between acceptance and activation.")
        images = self.verify_images(candidate)
        previous_images = self.verify_images(current)
        self.verify_volumes(current)
        containers = self.containers(current, all_states=True, allow_missing=True)
        self.verify_containers(current, containers)
        clone = not (same_implementation(old, new) and equivalent_backend(
            previous_images["backend"], images["backend"], previous_services["backend"], services["backend"],
            containers.get("backend", {}),
        ))
        require(not reuse_only or not clone, "Rollback requires proven backend runtime equivalence on the active generation.")
        self.set_generation(candidate, uuid4().hex if clone else self.generation(current)[0])
        self.configuration(candidate)
        self.configuration(candidate, isolated=True)
        with socket.socket() as reservation:
            # Closed probe connections from a previous candidate can still be in TIME_WAIT.
            if os.name == "posix":
                reservation.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                reservation.bind(("127.0.0.1", self.site.candidate_port))
                reservation.listen(1)
            except OSError as error:
                raise DeploymentError("The candidate loopback port is unavailable.") from error
        self.stop_state_helper()
        self.check_disk(current, clone)
        sync_tree_metadata(candidate)
        journal = {"format": 2, "state": state, "candidate": candidate.name,
                   "strategy": "clone" if clone else "reuse", "checkpoint": None}
        self.phase(journal, "prepared")
        try:
            self.stop(current, "frontend")
            self.phase(journal, "ingress_stopped")
            self.stop(current, "backend")
            self.assert_no_writers(current)
            self.phase(journal, "writers_stopped")
            self.check_disk(current, clone)
            checkpoint = self.checkpoint(current)
            self.phase(journal, "checkpoint_verified", checkpoint=checkpoint.parent.name)
            if clone:
                self.allocate_volumes(candidate)
                self.phase(journal, "volumes_allocated")
                # Checkpoint verification uses the original application contract. The candidate can migrate after startup.
                self.state_operation(candidate, "restore", checkpoint, image_release=current)
                self.phase(journal, "copy_verified")
            self.phase(journal, "candidate_starting")
            self.start(candidate, isolated=True)
            self.state_operation(candidate, "verify-candidate", checkpoint)
            self.phase(journal, "candidate_accepted")
            # active.json is the commit record. After it is durable, recovery only moves forward.
            write_json(self.active, {"current": candidate.name, "previous": current.name})
            self.phase(journal, "activation_committed")
            self.start(candidate)
            self.phase(journal, "ingress_verified")
        except Exception as error:
            if read_json(self.active)["current"] == candidate.name:
                raise DeploymentError(f"Activation is committed; public readiness requires forward recovery: {error}") from error
            print(f"Candidate rejected. Restoring the previous pair: {error}", file=sys.stderr, flush=True)
            health = self.recover()
            raise DeploymentError(f"Deployment failed. Previous generation restored; current acceptance: {health}.") from error
        self.clear_pending()
        print(f"Active release: {self.receipt(candidate)}", flush=True)

    def recover(self, *, allow_degraded=False):
        if not self.pending.is_file():
            print("No interrupted deployment requires recovery.", flush=True)
            return
        journal = read_json(self.pending)
        require(journal.get("format") == 2, "The previous deployer must recover this legacy journal before migration.")
        require(journal.get("phase") in PHASES and journal.get("strategy") in ("reuse", "clone"),
                "Unrecognized deployment journal phase or strategy.")
        active = read_json(self.active)
        candidate = self.releases / journal["candidate"]
        current = self.releases / journal["state"]["current"]
        committed = active == {"current": candidate.name, "previous": current.name}
        require(committed or active == journal["state"], "Active release does not match either transaction outcome.")
        self.stop_state_helper()
        if committed:
            if allow_degraded:
                health = self.restore_service(candidate)
            else:
                self.start(candidate)
                health = "passed"
            self.clear_pending()
            print(f"Recovered committed release {candidate.name}; current acceptance: {health}.", flush=True)
            return health
        health = self.restore_service(current)
        self.clear_pending()
        print(f"Recovered previous release {current.name}; current acceptance: {health}.", flush=True)
        return health

    def restore_service(self, release):
        self.configuration(release)
        self.verify_images(release)
        self.verify_volumes(release)
        self.stop(release, "frontend")
        self.stop(release, "backend")
        # Restore the registered containers even when an application health check is failing.
        for role in ROLES:
            self.compose(release, "up", "--no-build", "--pull", "never", "--detach", "--no-deps", role)
        self.verify_containers(release, self.containers(release, all_states=True))
        try:
            self.compose(release, "up", "--no-build", "--pull", "never", "--detach", "--wait", "--wait-timeout", "30")
            self.accept(release)
        except (DeploymentError, subprocess.SubprocessError, OSError, ValueError, URLError) as error:
            print(f"Registered release restored with degraded availability: {error}", file=sys.stderr, flush=True)
            return "degraded"
        return "passed"

    def rollback(self):
        state = read_json(self.active)
        require(state["previous"], "There is no previous release to roll back to.")
        current, previous = (self.releases / state[key] for key in ("current", "previous"))
        require(self.generation(current) == self.generation(previous)
                and same_implementation(self.receipt(current), self.receipt(previous)),
                "Cross-generation rollback requires an explicit data reconciliation plan. Keep the active generation.")
        self.switch(state, previous, reuse_only=True)


def production_site():
    config = Path("/etc/which-way")
    app = Path("/opt/which-way")
    backups = Path("/var/backups/which-way")
    helper = Path("/usr/local/libexec/which-way/release_state.py")
    for path in (app, app / ".ww-release", config, config / "docker", backups, helper.parent):
        mode = path.lstat()
        require(stat.S_ISDIR(mode.st_mode) and mode.st_uid == 0 and not mode.st_mode & 0o022,
                f"Deployment directory must be root-controlled: {path}")
    for path in (app / ".env.release", config / "compose.resources.yaml", config / "ugv-health-url"):
        mode = path.lstat()
        require(stat.S_ISREG(mode.st_mode) and mode.st_uid == 0 and not mode.st_mode & 0o077,
                f"Deployment settings must be private root-owned files: {path}")
    mode = helper.lstat()
    require(stat.S_ISREG(mode.st_mode) and mode.st_uid == 0 and not mode.st_mode & 0o022,
            "The independently installed checkpoint helper must be a root-controlled regular file.")
    ugv = (config / "ugv-health-url").read_text().strip()
    url = urlsplit(ugv)
    require(url.scheme == "https" and url.hostname and not url.username and not url.password
            and not url.query and not url.fragment and url.hostname != "whichway.worldarchive.uk"
            and re.fullmatch(r"https://[A-Za-z0-9.:-]+(?:/[A-Za-z0-9/_%.-]*)?", ugv),
            "Configure a separate HTTPS UGV health URL without credentials or query parameters.")
    return Site(app, config, backups,
                "which-way-release", 12781, "https://whichway.worldarchive.uk", ugv, state_helper=helper)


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
