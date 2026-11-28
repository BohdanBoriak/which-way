"""Prove same-volume recovery from a healthy but unacceptable release in a disposable project."""

import base64
import hashlib
import json
import secrets
import shutil
import subprocess
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

from backend.scripts.smoke_mvp import FORECAST
from deploy.checkpoint_smoke import checkpoint_operation
from deploy.deploy_release import BASE, FILES, REPOS, REQUEST, ROLES, SOURCE, Deployment, DeploymentError, Site, image_info, read_json, write_json


ROOT = Path(__file__).resolve().parents[1]
NEXT = "a" * 40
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


def stage(deployment, path, revision, refs, ids):
    path.mkdir(parents=True)
    for name in FILES:
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    shutil.copy2(deployment.site.app / ".env.release", path / "release.env")
    shutil.copy2(deployment.site.config / "compose.resources.yaml", path / "compose.resources.yaml")
    deployment.save_images(path, revision, "v0.1.0", refs, ids, was_local=True)


class IsolatedDeployment(Deployment):
    def git(self, *args):
        # The running baseline and candidate share the checkout's storage implementation.
        name = args[1].rsplit(":", 1)[1]
        return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", f"HEAD:{name}"])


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


def run_case(directory, ugv):
    project = "which-way-deploy-smoke-" + uuid4().hex[:10]
    port = 18153
    for name in ("app", "config", "backups"):
        (directory / name).mkdir()
    site = Site(directory / "app", directory / "config", directory / "backups",
                project, port, f"http://127.0.0.1:{port}", ugv)
    site.control.mkdir()
    deployment = IsolatedDeployment(site)
    keyfile = site.config / "operator.htpasswd"
    keyfile.write_text("operator:{SHA}" + base64.b64encode(hashlib.sha1(TOKEN.encode()).digest()).decode() + "\n")
    config = site.app / ".env.release"
    config.write_text(
        f"WHICH_WAY_OPERATOR_HTPASSWD={keyfile.as_posix()}\nWHICH_WAY_FRONTEND_PORT={port}\n"
        "WHICH_WAY_EVACUATION_PREVIEW=1\nWHICH_WAY_ROUTING_MARGIN_S=60\n",
    )
    (site.config / "compose.resources.yaml").write_text(
        'services:\n  backend:\n    cpus: 1.0\n    mem_limit: 512m\n    pids_limit: 128\n'
        '  frontend:\n    deploy:\n      resources:\n        limits:\n          cpus: "0.5"\n'
        '          memory: 96M\n          pids: 64\n',
    )
    releases = ({role: f"{project}-{role}:{version}" for role in ROLES} for version in ("initial", "candidate"))
    before_refs, after_refs = releases
    for refs, revision in ((before_refs, BASE), (after_refs, NEXT)):
        for role, ref in refs.items():
            subprocess.run(["docker", "build", "--tag", ref, "--label", f"org.opencontainers.image.revision={revision}",
                            "--label", f"org.opencontainers.image.source={SOURCE}",
                            "--label", "org.opencontainers.image.version=v0.1.0", str(ROOT / role)], check=True)
    before_ids = {role: image_info(ref)["Id"] for role, ref in before_refs.items()}
    after_ids = {role: image_info(ref)["Id"] for role, ref in after_refs.items()}
    assert all(before_ids[role] != after_ids[role] for role in ROLES)

    digest = "sha256:" + "b" * 64
    parsed = f"deploy {NEXT} v0.1.0 {digest} {digest}"
    assert REQUEST.fullmatch(parsed) and not REQUEST.fullmatch(parsed + " ; echo invalid")
    assert not REQUEST.fullmatch(parsed.replace(digest, "ghcr.io/unrelated@" + digest, 1))
    proof = image_info(after_refs["backend"])
    ref = REPOS["backend"] + "@" + digest
    proof["RepoDigests"] = [ref]
    deployment.verify_oci(proof, "backend", ref, NEXT, "v0.1.0")
    try:
        deployment.verify_oci(proof, "backend", ref, BASE, "v0.1.0")
    except DeploymentError:
        pass
    else:
        raise AssertionError("The image's incorrect revision was accepted.")

    old, candidate = (deployment.releases / name for name in ("initial", "candidate"))
    stage(deployment, old, BASE, before_refs, before_ids)
    stage(deployment, candidate, NEXT, after_refs, after_ids)
    state = {"current": old.name, "previous": None}
    write_json(deployment.active, state)
    nginx = candidate / FILES[1]
    good_nginx = nginx.read_bytes()
    nginx.write_bytes(good_nginx.replace(b"    location /api/ {",
                                        b"    location = /api/scenarios { return 503; }\n\n    location /api/ {"))
    try:
        deployment.start(old)
        incident = request(site, "/api/incidents", {"scenario_id": "scenario_demo_01"})["incident_id"]
        forecast = active_forecast(site, incident)
        manifest = request(site, forecast["manifest_url"])
        assert manifest["schema_version"] == "1.1"

        receipt = deployment.receipt(candidate)
        write_json(candidate / "receipt.json", {**receipt, "data_implementation": ["unreviewed-change"]})
        try:
            deployment.switch(state, candidate)
        except DeploymentError as error:
            assert "Data compatibility is unconfirmed" in str(error)
        else:
            raise AssertionError("An incompatible candidate was admitted.")
        assert not deployment.pending.exists() and not any(site.backups.iterdir())
        write_json(candidate / "receipt.json", receipt)

        try:
            deployment.switch(state, candidate)
        except DeploymentError as error:
            assert "previous release passed acceptance" in str(error), error
            assert "expected 200, got 503" in str(error.__cause__), error.__cause__
        else:
            raise AssertionError("Unacceptable candidate was left running.")

        assert not deployment.pending.exists() and read_json(deployment.active) == state
        assert {role: item["Image"] for role, item in deployment.containers(old).items()} == before_ids
        assert request(site, f"/api/incidents/{incident}")["forecast_id"] == forecast["forecast_id"]
        assert request(site, forecast["manifest_url"]) == manifest
        checkpoint = next(site.backups.iterdir()) / "db-state"
        checkpoint_operation(before_refs["backend"], checkpoint, "assert-receipt")
        print("PASS: 503 acceptance failure restored the exact previous image pair, intact forecast, and resource limits.")

        nginx.write_bytes(good_nginx)
        deployment.switch(state, candidate)
        assert read_json(deployment.active) == {"current": candidate.name, "previous": old.name}
        assert {role: item["Image"] for role, item in deployment.containers(candidate).items()} == after_ids
        newer = request(site, "/api/incidents", {"scenario_id": "scenario_demo_01"})["incident_id"]
        deployment.rollback()
        assert read_json(deployment.active) == {"current": old.name, "previous": candidate.name}
        assert request(site, f"/api/incidents/{newer}")["incident_id"] == newer
        assert request(site, forecast["manifest_url"]) == manifest
        print("PASS: successful activation and manual same-volume rollback preserved a newly created incident.")
    finally:
        try:
            for checkpoint in site.backups.glob("pre-*/db-state"):
                checkpoint_operation(before_refs["backend"], checkpoint, "clean")
        finally:
            deployment.compose(old, "down")


def main():
    with TemporaryDirectory(prefix="which-way-deploy-smoke-") as directory, ugv_fixture() as ugv:
        run_case(Path(directory), ugv)


if __name__ == "__main__":
    main()
