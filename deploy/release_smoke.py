"""Exercise release policy and roll back an isolated pair of local Compose projects."""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import secrets
import subprocess
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from backend.scripts.smoke_mvp import ALERT, CAMF_PROFILE, FORECAST, REFERENCE, ROLES_1_0
from deploy.checkpoint_smoke import checkpoint_operation


ROOT = Path(__file__).resolve().parents[1]
STATE_SCRIPT = ROOT / "deploy" / "release_state.py"
FIXTURES = """
from pathlib import Path

root = Path("/var/lib/which-way/artifacts")
staging = root / ".staging" / "test_only"
staging.mkdir(parents=True, exist_ok=True)
(staging / "manifest.json").write_text("INVISIBLE_SMOKE_STAGING_CANARY")
public = root / "forecasts" / "test_only"
public.mkdir(parents=True, exist_ok=True)
(public / "manifest.json").write_text("{}")
(public / "unlisted.geojson").write_text("INVISIBLE_SMOKE_UNLISTED_CANARY")
(public / "road_clock.geojson").symlink_to("unlisted.geojson")
"""
CHECK_PRIVATE_MARKER = """
from pathlib import Path

marker = b"24.0061234567"
for root in (Path("/var/lib/which-way/private"), Path("/var/lib/which-way/artifacts")):
    for file in root.rglob("*"):
        if file.is_file() and not file.is_symlink():
            assert marker not in file.read_bytes(), file.name
"""
SECRET_MARKERS = re.compile(
    rb"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,}|AKIA[A-Z0-9]{16}"
)


def inspect(kind, target):
    return json.loads(subprocess.check_output(["docker", kind, "inspect", target], text=True))[0]


def image_digest(path: Path) -> str:
    with path.open("rb") as archive:
        return hashlib.file_digest(archive, "sha256").hexdigest()


def run(port: int, restored_port: int) -> dict:
    project = "which-way-ww09-" + uuid4().hex[:10]
    prior_images = {role: f"{project}-{role}:v0.1.0" for role in ("backend", "frontend")}
    update_images = {role: f"{project}-{role}:local-update" for role in prior_images}
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    token = secrets.token_urlsafe(24)
    basic = base64.b64encode(f"operator:{token}".encode()).decode()

    def request(on, path, body=None, *, operator=False, raw=None):
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if operator:
            headers["Authorization"] = "Basic " + basic
        query = Request(f"http://127.0.0.1:{on}{path}", data, headers)
        try:
            response = urlopen(query, timeout=8)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read()

    def expect(path, status=200, body=None, *, operator=False, on=port, raw=None):
        received, headers, content = request(on, path, body, operator=operator, raw=raw)
        assert received == status, (path, received, content[:200])
        if headers.get_content_type() in ("application/json", "application/geo+json"):
            content = json.loads(content)
        return headers, content

    def incident():
        _, item = expect("/api/incidents", 201, {"scenario_id": "scenario_demo_01"}, operator=True)
        return item["incident_id"]

    def forecast(incident_id):
        _, accepted = expect(f"/api/incidents/{incident_id}/forecasts", 202, FORECAST, operator=True)
        limit = monotonic() + 30
        while True:
            _, job = expect("/api/forecasts/" + accepted["forecast_id"])
            if job["status"] == "completed":
                return job
            assert job["status"] in ("pending", "running") and monotonic() < limit, job
            sleep(.15)

    def bundle(job, *, on=port, version="1.0"):
        _, manifest = expect(job["manifest_url"], on=on)
        assert manifest["schema_version"] == version and manifest["forecast_id"] == job["forecast_id"]
        assert manifest["scenario_type"] == "synthetic"
        roles = ROLES_1_0 | ({"evacuation_deadlines"} if version == "1.1" else set())
        assert {layer["role"] for layer in manifest["layers"]} == roles
        artifacts = {layer["role"]: expect(layer["url"], on=on)[1] for layer in manifest["layers"]}
        assert all(layer["forecast_id"] == job["forecast_id"] for layer in artifacts.values())
        return manifest, artifacts

    with TemporaryDirectory(prefix="which-way-ww09-") as temporary:
        directory = Path(temporary)
        checkpoint = directory / "checkpoint"
        checkpoint.mkdir(mode=0o700)
        credential_file = directory / "operator.htpasswd"
        # Disposable local test credential. The deployment guide uses bcrypt.
        digest = base64.b64encode(hashlib.sha1(token.encode()).digest()).decode()
        credential_file.write_text(f"operator:{{SHA}}{digest}\n", encoding="ascii")
        env = {
            **os.environ, "WHICH_WAY_OPERATOR_HTPASSWD": str(credential_file),
            "WHICH_WAY_RELEASE_REVISION": revision, "WHICH_WAY_EVACUATION_PREVIEW": "0", "WHICH_WAY_ROUTING_MARGIN_S": "60",
        }

        def compose(*args, update=False, restored=False, capture=False):
            images = update_images if update else prior_images
            variables = {
                **env, "WHICH_WAY_BACKEND_IMAGE": images["backend"], "WHICH_WAY_FRONTEND_IMAGE": images["frontend"],
                "WHICH_WAY_RELEASE_VERSION": "v0.1.0-local-update" if update else "v0.1.0",
                "WHICH_WAY_EVACUATION_PREVIEW": "1" if update and not restored else "0",
                "WHICH_WAY_FRONTEND_PORT": str(restored_port if restored else port),
            }
            command = ["docker", "compose", "-f", "compose.release.yaml", "-p", project + ("-restore" if restored else "")]
            return subprocess.run(
                [*command, *args], cwd=ROOT, env=variables, check=True, capture_output=capture,
            ).stdout

        def state(operation, *, restored=False):
            return compose(
                "run", "--rm", "--no-deps", "--user", "0",
                "-v", f"{STATE_SCRIPT}:/ops/release_state.py:ro",
                "-v", f"{checkpoint}:/backup" + (":ro" if operation != "backup" else ""),
                "backend", "python", "/ops/release_state.py", operation, restored=restored,
            )

        restore_started = False
        checkpoint_image = None
        try:
            compose("config", "--quiet")
            compose("up", "--build", "--detach", "--wait", "--wait-timeout", "90")
            prior_ids = {role: inspect("image", image)["Id"] for role, image in prior_images.items()}
            frontend = inspect("container", compose("ps", "-q", "frontend", capture=True).decode().strip())
            backend = inspect("container", compose("ps", "-q", "backend", capture=True).decode().strip())
            assert not backend["HostConfig"]["PortBindings"]
            assert frontend["HostConfig"]["PortBindings"]["80/tcp"] == [{"HostIp": "127.0.0.1", "HostPort": str(port)}]
            volumes = {item["Destination"]: item for item in frontend["Mounts"]}
            assert not volumes["/srv/which-way/artifacts"]["RW"] and "/var/lib/which-way/private" not in volumes
            for info in (frontend, backend):
                assert info["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped"
                assert info["HostConfig"]["LogConfig"]["Config"] == {"max-file": "3", "max-size": "10m"}
                assert info["State"]["Health"]["Status"] == "healthy"
            assert expect("/api/health")[1] == {"status": "ok"}
            assert expect("/api/scenarios/scenario_demo_01")[1]["scenario_type"] == "synthetic"
            expect("/operator", 401)
            expect("/operator", operator=True)
            expect("/api/incidents", 401, {"scenario_id": "scenario_demo_01"})

            active_id = incident()
            expect(f"/api/incidents/{active_id}/forecasts", 401, FORECAST)
            job = forecast(active_id)
            original = bundle(job)
            assert expect(f"/api/incidents/{active_id}")[1]["forecast_id"] == job["forecast_id"]
            assert b'<div id="app"></div>' in expect(f"/citizen?incident_id={active_id}")[1]
            route_command = {
                "incident_id": active_id, "forecast_id": job["forecast_id"],
                "origin": {"type": "Point", "coordinates": [24.006, 49.01]},
                "departure_time": REFERENCE, "travel_mode": "driving",
            }
            headers, route = expect("/api/routes", body=route_command)
            assert headers["Cache-Control"] == "no-store" and route["status"] == "route_found" and route["duration_s"] == 132
            assert "explanation" not in route
            for query in ("?include_explanation=true", "?%69nclude_explanation=true"):
                expect("/api/routes" + query, 401, route_command)
            marker = {"type": "Point", "coordinates": [24.0061234567, 49.01]}
            # An off-node origin near a road is attached to the nearest node (WHICH_WAY_ROUTE_ATTACH_M); the marker
            # coordinates must still never be persisted (checked below).
            attached = expect("/api/routes", body={**route_command, "origin": marker})[1]
            assert attached["status"] == "route_found" and attached.get("origin_attachment_m") is not None, attached
            for departure, outcome in [("2026-11-27T12:35:11Z", "no_route"), ("2026-11-27T13:00:01Z", "insufficient_data")]:
                _, rejected = expect("/api/routes", body={**route_command, "departure_time": departure})
                assert rejected["status"] == outcome and "geometry" not in rejected
            expect("/api/alerts/encode", 401, {**CAMF_PROFILE, "alert": ALERT})
            _, encoded = expect("/api/alerts/encode", body={**CAMF_PROFILE, "alert": ALERT}, operator=True)
            _, decoded = expect("/api/alerts/decode", body={**CAMF_PROFILE, "encoded_message": encoded["encoded_message"]}, operator=True)
            assert decoded["demonstration_only"] and decoded["alert"]["duration_band"] == "under_6_hours"
            compose("exec", "-T", "backend", "python", "-c", FIXTURES)
            for path in (
                "/data", "/data/", f"/data/forecasts/{job['forecast_id']}/", "/data/.staging/test_only/manifest.json",
                "/data/forecasts/test_only/unlisted.geojson", "/data/private/incidents.sqlite3",
                "/private/incidents.sqlite3", "/incidents.sqlite3", "/.env.release",
            ):
                expect(path, 404)
            assert request(port, "/data/forecasts/test_only/road_clock.geojson")[0] in (403, 404)
            # The checkpoint rejects links. Remove the deliberately planted security fixture after probing Nginx.
            compose("exec", "-T", "backend", "python", "-c",
                    "from pathlib import Path; path = Path('/var/lib/which-way/artifacts/forecasts/test_only/road_clock.geojson'); "
                    "assert path.is_symlink(); path.unlink()")
            expect("/api/routes", 413, raw=b"x" * (64 * 1024 + 1))
            with ThreadPoolExecutor(max_workers=12) as executor:
                codes = list(executor.map(lambda _: request(port, "/api/routes", body=route_command)[0], range(24)))
            assert 429 in codes and set(codes) <= {200, 429}, codes
            compose("exec", "-T", "backend", "python", "-c", CHECK_PRIVATE_MARKER)

            static = compose("exec", "-T", "frontend", "tar", "-C", "/usr/share/nginx/html", "-cf", "-", ".", capture=True)
            checked_assets = 0
            with tarfile.open(fileobj=io.BytesIO(static), mode="r:") as archive:
                for member in archive.getmembers():
                    if member.isfile():
                        public_bytes = archive.extractfile(member).read()
                        assert not SECRET_MARKERS.search(public_bytes) and all(
                            secret.encode() not in public_bytes for secret in (token, basic, digest)
                        )
                        checked_assets += 1
            assert checked_assets > 0

            compose("stop", "frontend")
            compose("stop", "backend")
            checkpoint_image = prior_images["backend"]
            state("backup")
            state("verify")
            checkpoint_operation(checkpoint_image, checkpoint, "assert-receipt")
            images_archive = directory / "images.tar"
            subprocess.run(["docker", "image", "save", "--output", str(images_archive), *prior_images.values()], check=True)
            expected_image_digest = image_digest(images_archive)
            (directory / "image-ids.json").write_text(json.dumps(prior_ids), encoding="utf-8")
            compose("up", "--build", "--detach", "--wait", "--wait-timeout", "90", update=True)
            checkpoint_image = update_images["backend"]
            updated_ids = {role: inspect("image", image)["Id"] for role, image in update_images.items()}
            assert all(prior_ids[role] != updated_ids[role] for role in prior_ids)
            assert bundle(job) == original
            later = incident()
            preview = forecast(later)
            _, preview_layers = bundle(preview, version="1.1")
            deadlines = {item["properties"]["node_id"]: item["properties"]["latest_departure_time"]
                         for item in preview_layers["evacuation_deadlines"]["features"]}
            assert deadlines["demo_node_1"] == "2026-11-27T12:35:10Z"
            preview_route = {**route_command, "incident_id": later, "forecast_id": preview["forecast_id"]}
            _, comparison = expect("/api/routes?include_explanation=true", body=preview_route, operator=True)
            assert comparison["status"] == "route_found" and len(comparison["explanation"]["comparisons"]) == 3
            assert "explanation" not in expect("/api/routes", body=preview_route)[1]
            compose("restart", "backend", update=True)
            compose("up", "--no-build", "--detach", "--wait", "--wait-timeout", "90", update=True)
            assert expect(f"/api/incidents/{later}")[1]["forecast_id"] is not None and bundle(job) == original
            assert bundle(preview, version="1.1")[1] == preview_layers

            pinned_ids = json.loads((directory / "image-ids.json").read_bytes())
            subprocess.run(["docker", "image", "rm", *prior_images.values()], check=True)
            assert image_digest(images_archive) == expected_image_digest
            subprocess.run(["docker", "image", "load", "--input", str(images_archive)], check=True)
            assert {role: inspect("image", image)["Id"] for role, image in prior_images.items()} == pinned_ids
            restore_started = True
            checkpoint_operation(prior_images["backend"], checkpoint, "reject-corruption")
            state("verify", restored=True)
            state("restore", restored=True)
            compose("up", "--no-build", "--detach", "--wait", "--wait-timeout", "90", restored=True)
            for role, image_id in pinned_ids.items():
                container = compose("ps", "-q", role, restored=True, capture=True).decode().strip()
                assert inspect("container", container)["Image"] == image_id
            assert expect(f"/api/incidents/{active_id}", on=restored_port)[1]["forecast_id"] == job["forecast_id"]
            assert expect(f"/api/forecasts/{job['forecast_id']}", on=restored_port)[1] == job
            expect(f"/api/incidents/{later}", 404, on=restored_port)
            assert bundle(job, on=restored_port) == original
            assert expect("/api/routes", body=route_command, on=restored_port)[1] == route
            return {
                "release_checkout": revision, "mode": "isolated release validation",
                "manifest_1_0": "pass", "manifest_1_1": "pass",
                "frontend_bundle_files_checked": checked_assets, "backend_has_no_published_port": True,
                "operator_auth_and_citizen_api": "pass", "private_staging_and_unlisted_paths": "pass",
                "request_size_413": True, "request_rate_429": True, "synthetic_marker_not_persisted": True,
                "restart_and_update": "pass", "sqlite_artifacts_and_image_rollback": "pass",
                "checkpoint_format": 2,
                "citizen_http_entry": 200, "duration_s": route["duration_s"],
            }
        except Exception:
            compose("logs", "--tail", "45", update=True)
            if restore_started:
                compose("logs", "--tail", "45", restored=True)
            raise
        finally:
            try:
                if checkpoint_image:
                    checkpoint_operation(checkpoint_image, checkpoint, "clean")
            finally:
                if restore_started:
                    compose("down", restored=True)
                compose("down", update=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18151)
    parser.add_argument("--restore-port", type=int, default=18152)
    args = parser.parse_args()
    print(json.dumps(run(args.port, args.restore_port), indent=2))


if __name__ == "__main__":
    main()
