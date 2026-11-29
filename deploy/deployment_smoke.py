"""Exercise storage generations and recovery in a disposable Compose project."""

import base64
import io
import hashlib
import json
import secrets
import shutil
import subprocess
import tarfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.request import Request, urlopen
from urllib.error import URLError
from uuid import uuid4

from backend.scripts.smoke_mvp import FORECAST
from deploy.checkpoint_smoke import checkpoint_operation
from deploy.deploy_release import (
    FILES, PROJECT_LABEL, REPOS, REQUEST, ROLES, SOURCE, Deployment, DeploymentError, Site,
    image_info, read_json, storage_names, write_json,
)


ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_PRODUCTION = "1639404aaa2753b49bb479acf6b382de719ade67"
REVIEWED_MAIN = "f9355526d945e181d0e2a2c1a0f5d63a7a2845bf"
TOKEN = secrets.token_urlsafe(24)


class UGVFixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            status = 404
        else:
            status = 200 if self.headers.get("User-Agent") == "WhichWay-Release-Healthcheck/1.0" else 403
        self.send_response(status)
        self.end_headers()

    def log_message(self, *args):
        pass


@contextmanager
def ugv_fixture():
    server = ThreadingHTTPServer(("127.0.0.1", 0), UGVFixture)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/health"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def stage(deployment, path, revision, refs, ids, source=ROOT):
    path.mkdir(parents=True)
    for name in FILES:
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, target)
    shutil.copy2(deployment.site.app / ".env.release", path / "release.env")
    shutil.copy2(deployment.site.config / "compose.resources.yaml", path / "compose.resources.yaml")
    deployment.save_images(path, revision, "v0.1.0", refs, ids, was_local=True)


class IsolatedDeployment(Deployment):
    interrupted_phase = None

    def git(self, *args, env=None):
        return subprocess.check_output(["git", "-C", str(ROOT), *args], env=env)

    def phase(self, journal, phase, **details):
        super().phase(journal, phase, **details)
        if phase == self.interrupted_phase:
            raise Interrupted(phase)

    def accept(self, release, containers=None, *, isolated=False):
        if isolated:
            try:
                request(self.site, "/api/health")
            except URLError as error:
                assert isinstance(error.reason, OSError), error
            else:
                raise AssertionError("Production ingress reached an uncommitted candidate.")
        super().accept(release, containers, isolated=isolated)


class Interrupted(BaseException):
    pass


def checkout_images(root, name, revision):
    target = root / name
    target.mkdir()
    files = ("backend", "frontend", *FILES)
    archive = subprocess.check_output(["git", "-C", str(ROOT), "archive", "--format=tar", revision, *files])
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as source:
        source.extractall(target, filter="data")
    return target


def build_pair(project, name, revision, source):
    refs = {role: f"{project}-{role}:{name}" for role in ROLES}
    for role, ref in refs.items():
        subprocess.run(["docker", "build", "--tag", ref, "--label", f"org.opencontainers.image.revision={revision}",
                        "--label", f"org.opencontainers.image.source={SOURCE}",
                        "--label", "org.opencontainers.image.version=v0.1.0", str(source / role)], check=True)
    return refs, {role: image_info(ref)["Id"] for role, ref in refs.items()}


def add_migration_image(project, source_ref, directory, table):
    # A later test image actually mutates its attached database at startup.
    context = directory / table
    context.mkdir()
    (context / "Dockerfile").write_text(
        f'FROM {source_ref}\nCOPY migrate.py /migration-smoke.py\nCMD ["python", "/migration-smoke.py"]\n',
    )
    (context / "migrate.py").write_text(
        "import os, sqlite3\n"
        "with sqlite3.connect('/var/lib/which-way/private/incidents.sqlite3') as connection:\n"
        f"    connection.execute('CREATE TABLE IF NOT EXISTS {table} (value TEXT PRIMARY KEY)')\n"
        f"    connection.execute(\"INSERT OR IGNORE INTO {table} VALUES ('candidate')\")\n"
        "os.execvp('python', ['python', '-m', 'uvicorn', 'app.main:app', '--host', '0.0.0.0', '--port', '8000'])\n",
    )
    ref = f"{project}-backend:{table}"
    subprocess.run(["docker", "build", "--tag", ref, str(context)], check=True)
    return ref, image_info(ref)["Id"]


def request(site, path, body=None):
    basic = base64.b64encode(f"operator:{TOKEN}".encode()).decode()
    payload = None if body is None else json.dumps(body).encode()
    with urlopen(Request(site.public + path, data=payload, headers={
        "Content-Type": "application/json",
        **({"Authorization": "Basic " + basic} if payload is not None else {}),
    }), timeout=8) as response:
        return json.load(response)


def active_forecast(site, incident):
    accepted = request(site, f"/api/incidents/{incident}/forecasts", FORECAST)
    job = accepted["forecast_id"]
    until = monotonic() + 45
    while True:
        status = request(site, f"/api/forecasts/{job}")
        if status["status"] == "completed":
            return status
        assert status["status"] in {"pending", "running"} and monotonic() < until, status
        sleep(0.25)


def inject_unhealthy_proxy(release):
    nginx = release / FILES[1]
    original = nginx.read_bytes()
    broken = original.replace(b"    location /api/ {",
                              b"    location = /api/scenarios { return 503; }\n\n    location /api/ {")
    assert broken != original
    nginx.write_bytes(broken)


def seed_live_scenario(deployment, release):
    name = "scenario_live_release_smoke_01"
    program = f"""
from pathlib import Path
from app.scenarios import load_bundled_historical, ScenarioDefinition

definition = load_bundled_historical().model_dump(mode="json")
definition.update(name="Isolated persistence fixture", description="Archived inputs exercising the live scenario storage format.")
definition["inputs"].update(scenario_id={name!r}, scenario_type="current", terrain=None, land_cover=None)
definition = ScenarioDefinition.model_validate(definition)
root = Path("/var/lib/which-way/private")
(root / "live_scenarios").mkdir(exist_ok=True)
(root / "live_scenarios" / ({name!r} + ".json")).write_text(definition.model_dump_json())
prepared = root / "prepared" / "smoke"
prepared.mkdir(parents=True, exist_ok=True)
(prepared / "source.bin").write_bytes(b"prepared resource")
"""
    deployment.compose(release, "exec", "-T", "backend", "python", "-c", program)
    deployment.compose(release, "restart", "backend")
    deployment.start(release)
    assert request(deployment.site, f"/api/scenarios/{name}")["scenario_id"] == name
    return name


def migration_table(deployment, release, *, table="release_smoke_migration", stopped=False):
    code = """
import sqlite3, sys
with sqlite3.connect('file:/var/lib/which-way/private/incidents.sqlite3?mode=ro', uri=True) as connection:
    result = connection.execute("SELECT name FROM sqlite_master WHERE name = ?", [sys.argv[1]]).fetchone()
    print("present" if result else "absent")
"""
    if stopped:
        _, volumes = deployment.generation(release)
        image = deployment.receipt(release)["images"]["backend"]
        return subprocess.check_output([
            "docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
            "--mount", f"type=volume,source={volumes['private_storage']},target=/var/lib/which-way/private,readonly",
            "--entrypoint", "python", image, "-c", code, table,
        ]).strip()
    return deployment.compose(release, "exec", "-T", "backend", "python", "-c", code, table, capture=True).strip()


def run_case(directory, ugv):
    project = "which-way-deploy-smoke-" + uuid4().hex[:10]
    port = 18153
    for name in ("app", "config", "backups"):
        (directory / name).mkdir()
    site = Site(directory / "app", directory / "config", directory / "backups",
                project, port, f"http://127.0.0.1:{port}", ugv, candidate_port=18154)
    site.control.mkdir()
    deployment = IsolatedDeployment(site)
    keyfile = site.config / "operator.htpasswd"
    keyfile.write_text("operator:{SHA}" + base64.b64encode(hashlib.sha1(TOKEN.encode()).digest()).decode() + "\n")
    config = site.app / ".env.release"
    config.write_text(
        f"WHICH_WAY_OPERATOR_HTPASSWD={keyfile.as_posix()}\nWHICH_WAY_FRONTEND_PORT={port}\n"
        "WHICH_WAY_EVACUATION_PREVIEW=1\nWHICH_WAY_ROUTING_MARGIN_S=60\nWHICH_WAY_LIVE_FIRES=0\n",
    )
    (site.config / "compose.resources.yaml").write_text(
        'services:\n  backend:\n    cpus: 1.0\n    mem_limit: 512m\n    pids_limit: 128\n'
        '  frontend:\n    deploy:\n      resources:\n        limits:\n          cpus: "0.5"\n'
        '          memory: 96M\n          pids: 64\n',
    )
    old_source = checkout_images(directory, "previous", PREVIOUS_PRODUCTION)
    new_source = checkout_images(directory, "reviewed", REVIEWED_MAIN)
    before_refs, before_ids = build_pair(project, "initial", PREVIOUS_PRODUCTION, old_source)
    after_refs, after_ids = build_pair(project, "candidate", REVIEWED_MAIN, new_source)
    assert all(before_ids[role] != after_ids[role] for role in ROLES)

    digest = "sha256:" + "b" * 64
    parsed = f"deploy {REVIEWED_MAIN} v0.1.0 {digest} {digest}"
    assert REQUEST.fullmatch(parsed) and not REQUEST.fullmatch(parsed + " ; echo invalid")
    assert not REQUEST.fullmatch(parsed.replace(digest, "ghcr.io/unrelated@" + digest, 1))
    proof = image_info(after_refs["backend"])
    ref = REPOS["backend"] + "@" + digest
    proof["RepoDigests"] = [ref]
    deployment.verify_oci(proof, "backend", ref, REVIEWED_MAIN, "v0.1.0")
    try:
        deployment.verify_oci(proof, "backend", ref, PREVIOUS_PRODUCTION, "v0.1.0")
    except DeploymentError:
        pass
    else:
        raise AssertionError("The image's incorrect revision was accepted.")

    old, candidate = (deployment.releases / name for name in ("initial", "candidate"))
    stage(deployment, old, PREVIOUS_PRODUCTION, before_refs, before_ids, old_source)
    stage(deployment, candidate, REVIEWED_MAIN, after_refs, after_ids, new_source)
    assert deployment.receipt(old)["data_implementation"] != deployment.receipt(candidate)["data_implementation"]
    state = {"current": old.name, "previous": None}
    write_json(deployment.active, state)
    try:
        deployment.compose(old, "create", "--no-build", "--pull", "never")
        deployment.start(old)
        incident = request(site, "/api/incidents", {"scenario_id": "scenario_demo_01"})["incident_id"]
        forecast = active_forecast(site, incident)
        manifest = request(site, forecast["manifest_url"])
        assert manifest["schema_version"] == "1.1"

        deployment.switch(state, candidate)
        assert read_json(deployment.active) == {"current": candidate.name, "previous": old.name}
        assert {role: item["Image"] for role, item in deployment.containers(candidate).items()} == after_ids
        assert deployment.generation(candidate) != deployment.generation(old)
        assert request(site, f"/api/incidents/{incident}")["forecast_id"] == forecast["forecast_id"]
        assert request(site, forecast["manifest_url"]) == manifest
        print("PASS: exact previous production to reviewed main upgrade kept the incident and published forecast.")

        live = seed_live_scenario(deployment, candidate)
        live_incident = request(site, "/api/incidents", {"scenario_id": live})["incident_id"]
        migration_ref, migration_id = add_migration_image(project, after_refs["backend"], directory, "release_smoke_migration")
        migration_refs = {**after_refs, "backend": migration_ref}
        migration_ids = {**after_ids, "backend": migration_id}
        failed = deployment.releases / "failed-migration"
        stage(deployment, failed, REVIEWED_MAIN, migration_refs, migration_ids)
        failed_receipt = deployment.receipt(failed)
        fingerprint = failed_receipt["data_implementation"]
        write_json(failed / "receipt.json", {**failed_receipt, "data_implementation": ["d" * 40, *fingerprint[1:]]})
        inject_unhealthy_proxy(failed)
        stable = read_json(deployment.active)
        try:
            deployment.switch(stable, failed)
        except DeploymentError as error:
            assert "Previous generation restored" in str(error), error
            assert "expected 200, got 503" in str(error.__cause__), error.__cause__
        else:
            raise AssertionError("Unacceptable candidate was left running.")
        assert read_json(deployment.active) == stable and not deployment.pending.exists()
        assert migration_table(deployment, candidate) == b"absent"
        assert request(site, f"/api/incidents/{live_incident}")["scenario_id"] == live
        assert request(site, forecast["manifest_url"]) == manifest
        failed_generation = deployment.generation(failed)
        deployment.verify_volumes(failed)
        assert migration_table(deployment, failed, stopped=True) == b"present"
        print("PASS: failing migrated candidate retained separately; original data and services recovered.")

        repaired = deployment.releases / "repaired"
        stage(deployment, repaired, REVIEWED_MAIN, migration_refs, migration_ids)
        write_json(repaired / "receipt.json", {**deployment.receipt(repaired),
                                              "data_implementation": ["d" * 40, *fingerprint[1:]]})
        for point in ("ingress_stopped", "copy_verified"):
            deployment.interrupted_phase = point
            try:
                deployment.switch(stable, repaired)
            except Interrupted:
                pass
            else:
                raise AssertionError(f"Expected interruption at {point}")
            deployment.interrupted_phase = None
            deployment.recover()
            deployment.recover()
            assert read_json(deployment.active) == stable
            assert request(site, f"/api/scenarios/{live}")["scenario_id"] == live
        assert migration_table(deployment, candidate) == b"absent"

        inject_unhealthy_proxy(candidate)
        deployment.compose(candidate, "restart", "frontend")
        try:
            request(site, "/api/scenarios")
        except URLError as error:
            assert error.code == 503, error
        else:
            raise AssertionError("The active proxy was expected to be unhealthy.")
        deployment.interrupted_phase = "activation_committed"
        try:
            deployment.switch(stable, repaired)
        except Interrupted:
            pass
        else:
            raise AssertionError("Expected interruption after the activation commit.")
        deployment.interrupted_phase = None
        assert read_json(deployment.active)["current"] == repaired.name
        deployment.recover()
        deployment.recover()
        assert migration_table(deployment, repaired) == b"present"
        assert request(site, f"/api/scenarios/{live}")["scenario_id"] == live
        assert request(site, f"/api/incidents/{live_incident}")["scenario_id"] == live
        assert request(site, forecast["manifest_url"]) == manifest
        assert deployment.generation(failed) == failed_generation
        deployment.compose(repaired, "exec", "-T", "backend", "python", "-c",
                           "from pathlib import Path; assert Path('/var/lib/which-way/private/prepared/smoke/source.bin').read_bytes() == b'prepared resource'")
        print("PASS: copied-state migration, live scenarios, and forward recovery of a committed repair.")

        frontend_only = deployment.releases / "frontend-only"
        alt_frontend = f"{project}-frontend:frontend-only"
        subprocess.run(["docker", "tag", before_refs["frontend"], alt_frontend], check=True)
        stage(deployment, frontend_only, REVIEWED_MAIN, {**migration_refs, "frontend": alt_frontend},
              {**migration_ids, "frontend": before_ids["frontend"]})
        write_json(frontend_only / "receipt.json", {**deployment.receipt(frontend_only),
                                                    "data_implementation": ["d" * 40, *fingerprint[1:]]})
        deployment.switch(read_json(deployment.active), frontend_only)
        assert deployment.generation(frontend_only) == deployment.generation(repaired)
        newer = request(site, "/api/incidents", {"scenario_id": live})["incident_id"]
        deployment.rollback()
        assert read_json(deployment.active) == {"current": repaired.name, "previous": frontend_only.name}
        assert request(site, f"/api/incidents/{newer}")["incident_id"] == newer
        assert request(site, forecast["manifest_url"]) == manifest
        extra = deployment.releases / "next-backend"
        table = "release_smoke_migration_two"
        extra_ref, extra_id = add_migration_image(project, migration_ref, directory, table)
        stage(deployment, extra, REVIEWED_MAIN, {**migration_refs, "backend": extra_ref},
              {**migration_ids, "backend": extra_id})
        write_json(extra / "receipt.json", {**deployment.receipt(extra),
                                           "data_implementation": ["e" * 40, *fingerprint[1:]]})
        deployment.switch(read_json(deployment.active), extra)
        assert deployment.generation(extra) != deployment.generation(repaired)
        assert migration_table(deployment, extra) == b"present"
        assert migration_table(deployment, extra, table=table) == b"present"
        assert request(site, f"/api/incidents/{newer}")["scenario_id"] == live
        assert request(site, forecast["manifest_url"]) == manifest
        checkpoint = next(site.backups.iterdir()) / "db-state"
        checkpoint_operation(before_refs["backend"], checkpoint, "assert-receipt")
        print("PASS: frontend-only reuse, same-generation rollback and third cloned activation retained writes and resource isolation.")
    finally:
        try:
            for checkpoint in site.backups.glob("pre-*/db-state"):
                checkpoint_operation(before_refs["backend"], checkpoint, "clean")
        finally:
            deployment.compose(old, "down")
            selected = subprocess.check_output(
                ["docker", "volume", "ls", "--filter", f"label={PROJECT_LABEL}={project}", "--format", "{{.Name}}"],
            ).decode().splitlines()
            for volume in [*storage_names(project, None).values(), *selected]:
                subprocess.run(["docker", "volume", "rm", volume], check=False)


def main():
    with TemporaryDirectory(prefix="which-way-deploy-smoke-") as directory, ugv_fixture() as ugv:
        run_case(Path(directory), ugv)


if __name__ == "__main__":
    main()
