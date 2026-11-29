"""Offline transaction, capacity and checkpoint regressions for the host deployer."""

import copy
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from deploy import release_state
from deploy.deploy_release import (
    FILES, GENERATION_LABEL, MIN_FREE_RESERVE, PROJECT_LABEL, Deployment, DeploymentError, Site,
    check_headroom, equivalent_backend, read_json, same_implementation, storage_names, volume_metadata, write_json,
)


PROJECT = "which-way-test"
TOKEN = "a" * 32
FINGERPRINT = ["b" * 40] * 4
BACKEND_IMAGE = {
    "Id": "sha256:" + "b" * 64, "Os": "linux", "Architecture": "amd64",
    "RootFS": {"Type": "layers", "Layers": ["sha256:" + "a" * 64]},
    "Config": {
        "Env": ["BASE=default"], "Entrypoint": ["python"], "Cmd": ["server.py"],
        "WorkingDir": "/app", "User": "10001:10001",
        "Labels": {"org.opencontainers.image.version": "v0.1.0", "org.opencontainers.image.revision": "a" * 40},
    },
}


class ConfigurationTests(unittest.TestCase):
    def test_only_confirmed_equal_fingerprints_reuse_storage(self):
        known = {"data_implementation": FINGERPRINT}
        self.assertTrue(same_implementation(known, known))
        for previous, candidate in (({}, {}), (known, {}), (known, {"data_implementation": ["a" * 40] * 4}),
                                    ({"data_implementation": ["bogus"]}, {"data_implementation": ["bogus"]})):
            with self.subTest(previous=previous, candidate=candidate):
                self.assertFalse(same_implementation(previous, candidate))

    def test_runtime_equivalence_ignores_only_release_identity(self):
        old = copy.deepcopy(BACKEND_IMAGE)
        new = copy.deepcopy(old)
        new["Id"] = "sha256:" + "c" * 64
        new["Config"]["Labels"] = {
            "org.opencontainers.image.revision": "b" * 40, "org.opencontainers.image.version": "v0.2.0",
        }
        old_service = {"image": "backend:old", "environment": {"FEATURE": "on", "BASE": "overridden"}}
        new_service = {**old_service, "image": "backend:new"}
        active = {"Config": {**old["Config"], "Env": ["FEATURE=on", "BASE=overridden"]}}
        self.assertTrue(equivalent_backend(old, new, old_service, new_service, active))
        variants = (
            ({**new, "RootFS": {}}, new_service, active),
            ({**new, "RootFS": {"Type": "layers", "Layers": ["sha256:" + "d" * 64]}}, new_service, active),
            ({**new, "Config": {**new["Config"], "Env": ["BASE=different"]}}, new_service, active),
            ({**new, "Config": {**new["Config"], "Entrypoint": ["python3"]}}, new_service, active),
            ({**new, "Config": {**new["Config"], "Cmd": ["other.py"]}}, new_service, active),
            ({**new, "Config": {**new["Config"], "Labels": {"other": "changed"}}}, new_service, active),
            (new, {**new_service, "environment": {"FEATURE": "off"}}, active),
            (new, {**new_service, "command": ["new-command"]}, active),
            (new, new_service, {"Config": {**active["Config"], "Env": ["BASE=overridden", "FEATURE=drift"]}}),
            (new, new_service, {}),
        )
        for image, service, container in variants:
            with self.subTest(image=image, service=service, container=container):
                self.assertFalse(equivalent_backend(old, image, old_service, service, container))

    def test_volume_identity_is_derived_and_local(self):
        volumes = storage_names(PROJECT, TOKEN)
        self.assertEqual(volumes["private_storage"], f"{PROJECT}-wwg-{TOKEN}-private_storage")
        for value in ("/var/lib/private", "ugv_database", "../other", TOKEN + "\n", 42):
            with self.assertRaises(DeploymentError):
                storage_names(PROJECT, value)
        entry = {"Name": volumes["private_storage"], "Driver": "local", "Scope": "local", "Options": None,
                 "Labels": {PROJECT_LABEL: PROJECT, GENERATION_LABEL: TOKEN}}
        volume_metadata(entry, volumes, TOKEN, PROJECT)
        for settings in ({"Options": {"device": "/host"}}, {"Labels": {}}, {"Name": "other"}, {"Driver": "other"}):
            with self.assertRaises(DeploymentError):
                volume_metadata({**entry, **settings}, volumes, TOKEN, PROJECT)

    def test_combines_checkpoint_and_generation_headroom_on_a_shared_filesystem(self):
        mib = 1024 * 1024
        estimate = {"sizes": [30 * mib, 100 * mib], "database": 10 * mib,
                    "filesystems": [{"device": 4, "free": MIN_FREE_RESERVE + 200 * mib}] * 2}
        backup = estimate["filesystems"][0]
        check_headroom(estimate, backup, clone=False)
        with self.assertRaisesRegex(DeploymentError, "Insufficient storage headroom"):
            check_headroom(estimate, backup, clone=True)
        check_headroom(estimate, {**backup, "device": 5}, clone=True)

    def test_release_receipts_infer_legacy_names_and_reject_arbitrary_names(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary)
            deployment = Deployment(Site(path, path, path, PROJECT, 18153, "", ""))
            write_json(path / "receipt.json", {})
            self.assertEqual(deployment.generation(path), (None, storage_names(PROJECT, None)))
            deployment.set_generation(path, TOKEN)
            self.assertEqual(deployment.generation(path), (TOKEN, storage_names(PROJECT, TOKEN)))
            receipt = deployment.receipt(path)
            receipt["storage"]["volumes"]["private_storage"] = "ugv-private"
            write_json(path / "receipt.json", receipt)
            with self.assertRaisesRegex(DeploymentError, "Unexpected persistent volume names"):
                deployment.generation(path)

    def test_rejects_unexpected_mounts_and_the_other_services_port(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary)
            deployment = Deployment(Site(path, path, path, PROJECT, 18153, "", "", candidate_port=12780))
            images = {"backend": "fixture/backend", "frontend": "fixture/frontend"}
            write_json(path / "receipt.json", {"images": images})
            credential = path / "operator.htpasswd"
            credential.touch()
            backend = {
                "image": images["backend"], "read_only": True, "tmpfs": ["/tmp"], "networks": {"default": None},
                "environment": {"WHICH_WAY_EVACUATION_PREVIEW": "1", "WHICH_WAY_ROUTING_MARGIN_S": "60",
                                "WHICH_WAY_PRIVATE_DIR": "/var/lib/which-way/private",
                                "WHICH_WAY_PUBLIC_ARTIFACTS_DIR": "/var/lib/which-way/artifacts"},
                "volumes": [
                    {"type": "volume", "source": "private_storage", "target": "/var/lib/which-way/private"},
                    {"type": "volume", "source": "public_artifacts", "target": "/var/lib/which-way/artifacts"},
                ],
                "cpus": 1, "mem_limit": 512 * 1024 * 1024, "pids_limit": 128,
            }
            frontend = {
                "image": images["frontend"], "networks": {"default": None}, "secrets": [{"source": "operator_htpasswd"}],
                "ports": [{"target": 80, "host_ip": "127.0.0.1", "published": 18153, "protocol": "tcp"}],
                "volumes": [
                    {"type": "volume", "source": "public_artifacts", "target": "/srv/which-way/artifacts", "read_only": True},
                    {"type": "bind", "source": str(path / FILES[1]), "target": "/etc/nginx/conf.d/default.conf",
                     "read_only": True},
                ],
                "cpus": 0.5, "mem_limit": 96 * 1024 * 1024, "pids_limit": 64,
            }
            valid = {"name": PROJECT, "networks": {"default": {"name": f"{PROJECT}_default"}},
                     "volumes": {key: {"name": name} for key, name in storage_names(PROJECT, None).items()},
                     "secrets": {"operator_htpasswd": {"file": str(credential)}},
                     "services": {"backend": backend, "frontend": frontend}}
            with patch.object(deployment, "compose", return_value=json.dumps(valid).encode()):
                deployment.configuration(path)
                with self.assertRaisesRegex(DeploymentError, "Invalid candidate loopback port"):
                    deployment.configuration(path, isolated=True)
            changed = copy.deepcopy(valid)
            changed["services"]["backend"]["volumes"].append(
                {"type": "bind", "source": "/unexpected", "target": "/untrusted"},
            )
            with patch.object(deployment, "compose", return_value=json.dumps(changed).encode()):
                with self.assertRaisesRegex(DeploymentError, "Unexpected backend mounts"):
                    deployment.configuration(path)
            with patch.object(deployment, "compose", side_effect=[json.dumps(valid).encode(), json.dumps(changed).encode()]):
                with self.assertRaisesRegex(DeploymentError, "override changes non-resource"):
                    deployment.configuration(path)


class Interrupted(BaseException):
    pass


class IsolatedTransaction(Deployment):
    def __init__(self, site):
        super().__init__(site)
        self.trace = []
        self.interrupt = None
        self.failed_operation = None
        self.environments = {}

    def configuration(self, release, **kwargs):
        return {"backend": {"environment": self.environments.get(release.name, {})}, "frontend": {}}

    def verify_images(self, release):
        return {"backend": BACKEND_IMAGE}

    def verify_volumes(self, release):
        pass

    def allocate_volumes(self, release):
        self.trace.append(("allocate", release.name))

    def containers(self, release, **kwargs):
        return {"backend": {"Config": BACKEND_IMAGE["Config"]}}

    def verify_containers(self, release, containers, **kwargs):
        pass

    def accept(self, release, containers=None, **kwargs):
        pass

    def check_disk(self, release, clone):
        self.trace.append(("disk", clone))

    def assert_no_writers(self, release):
        pass

    def checkpoint(self, release):
        self.trace.append(("checkpoint", release.name))
        return self.site.backups / "checkpoint" / "db-state"

    def start(self, release, *, isolated=False):
        self.trace.append(("start", release.name, isolated))
        if self.failed_operation == "public" and not isolated:
            raise DeploymentError("public readiness fault")

    def compose(self, release, *args, **kwargs):
        self.trace.append((release.name, *args))

    def state_operation(self, release, operation, checkpoint=None, *, image_release=None):
        self.trace.append((operation, release.name))
        if self.failed_operation == operation:
            raise subprocess.CalledProcessError(1, [operation])

    def stop_state_helper(self):
        pass

    def phase(self, journal, phase, **details):
        super().phase(journal, phase, **details)
        if self.interrupt == phase:
            raise Interrupted(phase)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        site = Site(root, root, root, PROJECT, 18153, "", "", candidate_port=0)
        self.deployment = IsolatedTransaction(site)
        self.initial, self.candidate = (self.deployment.releases / name for name in ("initial", "candidate"))
        for release, fingerprint in ((self.initial, FINGERPRINT), (self.candidate, ["c" * 40] * 4)):
            release.mkdir(parents=True)
            write_json(release / "receipt.json", {"data_implementation": fingerprint})
        self.state = {"current": self.initial.name, "previous": None}
        write_json(self.deployment.active, self.state)

    def test_failed_data_copy_restores_the_old_generation(self):
        d = self.deployment
        d.failed_operation = "restore"
        with self.assertRaisesRegex(DeploymentError, "Previous generation restored"):
            d.switch(self.state, self.candidate)
        self.assertIn(("restore", self.candidate.name), d.trace)
        self.assertNotIn(("start", self.candidate.name, True), d.trace)
        self.assertEqual(read_json(d.active), self.state)
        self.assertIsNone(d.generation(self.initial)[0])
        self.assertIsNotNone(d.generation(self.candidate)[0])
        self.assertFalse(d.pending.exists())

    def test_same_backend_reuses_the_storage_generation(self):
        d = self.deployment
        write_json(self.candidate / "receipt.json", {"data_implementation": FINGERPRINT})
        d.set_generation(self.initial, TOKEN)
        d.switch(self.state, self.candidate)
        self.assertEqual(d.generation(self.candidate), d.generation(self.initial))
        self.assertNotIn(("allocate", self.candidate.name), d.trace)
        self.assertLess(d.trace.index(("start", self.candidate.name, True)),
                        d.trace.index(("start", self.candidate.name, False)))

    def test_failed_candidate_with_changed_environment_and_equal_source_uses_its_own_generation(self):
        d = self.deployment
        write_json(self.candidate / "receipt.json", {"data_implementation": FINGERPRINT})
        d.set_generation(self.initial, TOKEN)
        d.environments[self.candidate.name] = {"FEATURE": "new"}
        d.failed_operation = "verify-candidate"
        with self.assertRaisesRegex(DeploymentError, "Previous generation restored"):
            d.switch(self.state, self.candidate)
        self.assertNotEqual(d.generation(self.candidate), d.generation(self.initial))
        self.assertEqual(d.generation(self.initial)[0], TOKEN)
        self.assertLess(d.trace.index(("restore", self.candidate.name)), d.trace.index(("start", self.candidate.name, True)))
        self.assertEqual(read_json(d.active), self.state)
        self.assertFalse(d.pending.exists())

    def test_rollback_rejects_changed_runtime_even_on_a_shared_generation(self):
        d = self.deployment
        write_json(self.candidate / "receipt.json", {"data_implementation": FINGERPRINT})
        d.environments[self.candidate.name] = {"FEATURE": "new"}
        write_json(d.active, {**self.state, "previous": self.candidate.name})
        with self.assertRaisesRegex(DeploymentError, "requires proven backend runtime equivalence"):
            d.rollback()
        self.assertFalse(d.pending.exists())
        self.assertEqual(d.trace, [])

    def test_interruptions_recover_idempotently_before_and_after_commit(self):
        d = self.deployment
        for phase in ("prepared", "ingress_stopped", "writers_stopped", "checkpoint_verified",
                      "volumes_allocated", "copy_verified", "candidate_starting", "candidate_accepted",
                      "activation_committed", "ingress_verified"):
            with self.subTest(phase=phase):
                write_json(d.active, self.state)
                d.interrupt = phase
                d.trace.clear()
                with self.assertRaises(Interrupted):
                    d.switch(self.state, self.candidate)
                self.assertEqual(read_json(d.pending)["phase"], phase)
                committed = phase in ("activation_committed", "ingress_verified")
                d.trace.clear()
                d.recover()
                if committed:
                    self.assertEqual(d.trace, [("start", self.candidate.name, False)])
                    self.assertEqual(read_json(d.active)["current"], self.candidate.name)
                else:
                    self.assertEqual(read_json(d.active), self.state)
                    self.assertIn((self.initial.name, "stop", "backend"), d.trace)
                count = len(d.trace)
                d.recover()
                self.assertEqual(len(d.trace), count)
                self.assertFalse(d.pending.exists())

    def test_post_commit_public_failure_retains_the_new_generation_for_forward_recovery(self):
        d = self.deployment
        d.failed_operation = "public"
        with self.assertRaisesRegex(DeploymentError, "Activation is committed"):
            d.switch(self.state, self.candidate)
        self.assertEqual(read_json(d.active)["current"], self.candidate.name)
        self.assertTrue(d.pending.is_file())
        d.failed_operation = None
        d.recover()
        with self.assertRaisesRegex(DeploymentError, "Cross-generation rollback"):
            d.rollback()

    def test_insufficient_space_fails_before_stopping_ingress(self):
        d = self.deployment
        with patch.object(d, "check_disk", side_effect=DeploymentError("Insufficient storage headroom")):
            with self.assertRaisesRegex(DeploymentError, "Insufficient storage headroom"):
                d.switch(self.state, self.candidate)
        self.assertFalse(d.pending.exists())
        self.assertEqual(d.trace, [])

    def test_resource_changes_fail_before_stopping_ingress(self):
        d = self.deployment
        services = {"backend": {"cpus": 1, "mem_limit": 512, "pids_limit": 128}, "frontend": {}}
        changed = {**services, "backend": {**services["backend"], "pids_limit": 256}}
        with patch.object(d, "configuration", side_effect=[changed, services]):
            with self.assertRaisesRegex(DeploymentError, "changes effective application resource limits"):
                d.switch(self.state, self.candidate)
        self.assertEqual(d.trace, [])

    def test_a_live_listener_on_the_candidate_port_blocks_cutover(self):
        d = self.deployment
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            d.site = replace(d.site, candidate_port=listener.getsockname()[1])
            with self.assertRaisesRegex(DeploymentError, "candidate loopback port is unavailable"):
                d.switch(self.state, self.candidate)
        self.assertFalse(d.pending.exists())
        self.assertEqual(d.trace, [])

    def test_a_stale_request_cannot_trigger_recovery_or_a_switch(self):
        d = self.deployment
        write_json(self.initial / "receipt.json", {"revision": "d" * 40})
        write_json(d.pending, {"pending": True})
        with patch.object(d, "check_main"), patch.object(d, "git", side_effect=subprocess.CalledProcessError(1, ["git"])), \
                patch.object(d, "recover") as recover:
            with self.assertRaises(subprocess.CalledProcessError):
                d.deploy("a" * 40, "v0.1.0", "sha256:" + "a" * 64, "sha256:" + "b" * 64)
            recover.assert_not_called()
        self.assertEqual(read_json(d.active), self.state)


class CandidatePreservationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.backup = root / "backup"
        snapshot = self.backup / "state"
        baseline = snapshot / "private"
        baseline_public = snapshot / "public"
        baseline.mkdir(parents=True)
        baseline_public.mkdir()
        self.private, self.public = root / "private", root / "public"
        for name, content in (
            ("live_scenarios/scenario_live_01.json", '{"name":"Original live scenario"}'),
            ("prepared/emsr435/resources/data.bin", "original resource"),
        ):
            path = baseline / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        with closing(sqlite3.connect(baseline / release_state.DATABASE)) as database, database:
            database.executescript("""
                CREATE TABLE incidents (incident_id TEXT PRIMARY KEY, scenario_id TEXT, created_at TEXT, status TEXT, forecast_id TEXT);
                CREATE TABLE forecasts (
                    forecast_id TEXT PRIMARY KEY, incident_id TEXT, scenario_id TEXT, created_at TEXT, request_json TEXT,
                    snapshot_json TEXT, status TEXT, stage TEXT, started_at TEXT, finished_at TEXT, error_code TEXT,
                    error_message TEXT, manifest_url TEXT, receipt_json TEXT, integrity_failed_at TEXT, road_clock_sha256 TEXT
                );
                CREATE TABLE forecast_science (forecast_id TEXT PRIMARY KEY, metadata_json TEXT);
                CREATE TABLE forecast_road_clock (forecast_id TEXT PRIMARY KEY, result_json TEXT);
                INSERT INTO incidents VALUES ('existing', 'demo', '01', 'active', 'published'),
                    ('recovering', 'demo', '02', 'created', NULL), ('interrupted', 'demo', '03', 'created', NULL);
                INSERT INTO forecasts (forecast_id, incident_id, scenario_id, created_at, request_json, snapshot_json, status,
                                       stage, receipt_json, road_clock_sha256)
                VALUES ('published', 'existing', 'demo', '04', '{}', '{}', 'completed', 'publication', 'published receipt', 'sealed'),
                       ('older', 'existing', 'demo', '01', '{}', '{}', 'completed', 'publication', 'older receipt', NULL),
                       ('queued', 'existing', 'demo', '05', '{}', '{}', 'pending', NULL, NULL, NULL),
                       ('sealed', 'recovering', 'demo', '06', '{}', '{}', 'running', 'publication', 'recovery receipt', 'sealed'),
                       ('in_progress', 'interrupted', 'demo', '07', '{}', '{}', 'running', 'forecast', NULL, NULL);
                INSERT INTO forecast_science VALUES ('published', '{}');
                INSERT INTO forecast_road_clock VALUES ('published', '{}'), ('sealed', '{}');
            """)
        write_json(snapshot / "checksums.json", {
            "format": 2, "inventory": release_state.inventory(baseline, baseline_public),
        })
        shutil.copytree(baseline, self.private)
        self.public.mkdir()
        paths = patch.multiple(release_state, PRIVATE=self.private, PUBLIC=self.public, BACKUP=self.backup)
        paths.start()
        self.addCleanup(paths.stop)
        verification = patch.object(release_state, "verified_application", return_value=["older", "published"])
        self.verified = verification.start()
        self.addCleanup(verification.stop)

    def execute(self, statement):
        with closing(sqlite3.connect(self.private / release_state.DATABASE)) as database, database:
            database.executescript(statement)

    def test_accepts_unchanged_records_and_documented_recovery(self):
        self.assertEqual(release_state.verify_candidate(), 2)
        self.execute("""
            UPDATE forecasts SET status='completed', finished_at='08', manifest_url='/data/forecasts/sealed/manifest.json'
            WHERE forecast_id='sealed';
            UPDATE forecasts SET status='failed', finished_at='08', error_code='job_interrupted'
            WHERE forecast_id='in_progress';
            UPDATE forecasts SET status='completed', finished_at='09', manifest_url='/data/forecasts/queued/manifest.json'
            WHERE forecast_id='queued';
            UPDATE incidents SET status='active', forecast_id='sealed' WHERE incident_id='recovering';
            UPDATE incidents SET forecast_id='queued' WHERE incident_id='existing';
        """)
        self.verified.return_value += ["sealed", "queued"]
        self.assertEqual(release_state.verify_candidate(), 4)

    def test_missing_or_mutated_rows_and_links_are_rejected(self):
        database = self.private / release_state.DATABASE
        original = database.read_bytes()
        for statement, error in (
            ("DELETE FROM incidents WHERE incident_id='recovering'", "incident identities"),
            ("UPDATE incidents SET forecast_id='older' WHERE incident_id='existing'", "incident forecast relationship"),
            ("UPDATE incidents SET status='created',forecast_id=NULL WHERE incident_id='existing'", "incident forecast relationship"),
            ("DELETE FROM forecasts WHERE forecast_id='queued'", "forecast identities"),
            ("DELETE FROM forecasts WHERE forecast_id='in_progress'", "forecast identities"),
            ("UPDATE forecasts SET snapshot_json='[]' WHERE forecast_id='queued'", "forecast identities"),
            ("UPDATE forecasts SET receipt_json='replaced' WHERE forecast_id='published'", "terminal forecast"),
            ("UPDATE forecasts SET status='pending' WHERE forecast_id='sealed'", "documented recovery"),
            ("DELETE FROM forecast_science WHERE forecast_id='published'", "forecast science or Road Clock"),
            ("UPDATE forecast_road_clock SET result_json='[]' WHERE forecast_id='sealed'", "forecast science or Road Clock"),
        ):
            with self.subTest(statement=statement):
                database.write_bytes(original)
                self.execute(statement)
                with self.assertRaisesRegex(ValueError, error):
                    release_state.verify_candidate()

    def test_checkpointed_completed_jobs_must_still_have_verified_publications(self):
        self.verified.return_value = ["older"]
        with self.assertRaisesRegex(ValueError, "verified checkpointed forecast publications"):
            release_state.verify_candidate()

    def test_rejects_live_definition_substitution_and_missing_prepared_resource(self):
        definition = self.private / "live_scenarios" / "scenario_live_01.json"
        definition.write_text('{"name":"Same filename, different scenario"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed checkpointed live scenarios"):
            release_state.verify_candidate()
        definition.write_text('{"name":"Original live scenario"}', encoding="utf-8")
        (self.private / "prepared" / "emsr435" / "resources" / "data.bin").unlink()
        with self.assertRaisesRegex(ValueError, "lost checkpointed private resources"):
            release_state.verify_candidate()


@unittest.skipUnless(os.name == "posix", "Linux ownership, modes and directory fsync")
class CheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.private, self.public, self.backup = (root / name for name in ("private", "public", "backup"))
        for path in (self.private, self.public, self.backup):
            path.mkdir(mode=0o700)
        paths = patch.multiple(release_state, PRIVATE=self.private, PUBLIC=self.public, BACKUP=self.backup)
        paths.start()
        self.addCleanup(paths.stop)
        mocked_validation = patch.object(release_state, "verified_application", return_value=[])
        mocked_validation.start()
        self.addCleanup(mocked_validation.stop)
        self.database = self.private / release_state.DATABASE
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE records (value TEXT)")
            connection.execute("INSERT INTO records VALUES ('keep')")
        self.database.chmod(0o600)

    def test_complete_checkpoint_retains_permissions_and_all_private_and_public_namespaces(self):
        directories = ((self.private, "live_scenarios/live_demo.json"), (self.private, "prepared/emsr435/raw/input.bin"),
                       (self.public, ".quarantine/example"), (self.public, "forecasts/test/manifest.json"))
        for parent, name in directories:
            file = parent / name
            file.parent.mkdir(parents=True, mode=0o700)
            file.write_text(name)
            file.chmod(0o640)
        release_state.backup()
        version, _ = release_state.verified_checkpoint()
        self.assertEqual(version, 2)
        restored_private, restored_public = (self.private.parent / name for name in ("dest-private", "dest-public"))
        restored_private.mkdir()
        restored_public.mkdir()
        with patch.multiple(release_state, PRIVATE=restored_private, PUBLIC=restored_public):
            release_state.restore()
        checkpoint = self.backup / "state"
        self.assertEqual(release_state.inventory(restored_private, restored_public),
                         json.loads((checkpoint / "checksums.json").read_text())["inventory"])
        file = checkpoint / "private" / "live_scenarios" / "live_demo.json"
        file.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "metadata do not match"):
            release_state.verified_checkpoint()

    def test_backup_rejects_links_instead_of_following_or_dropping_them(self):
        (self.private / "unexpected").symlink_to(self.backup)
        with self.assertRaisesRegex(ValueError, "link or unsupported"):
            release_state.backup()
        self.assertFalse((self.backup / "state").exists())

    def test_legacy_inventory_is_recognized_as_incomplete_format_one(self):
        snapshot = self.backup / "state"
        (snapshot / "forecasts").mkdir(parents=True)
        database = snapshot / release_state.DATABASE
        database.write_bytes(self.database.read_bytes())
        (snapshot / "checksums.json").write_text(json.dumps({database.name: release_state.digest(database)}))
        with patch.object(release_state, "verified_forecasts", return_value=[]):
            self.assertEqual(release_state.verified_checkpoint(), (1, []))

    def test_sqlite_backup_replays_sealed_wal_without_modifying_source(self):
        with sqlite3.connect(self.database) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("INSERT INTO records VALUES ('wal data')")
            connection.commit()
            before = self.database.with_name(self.database.name + "-wal").read_bytes()
            release_state.backup()
            self.assertEqual(self.database.with_name(self.database.name + "-wal").read_bytes(), before)
        copied = self.backup / "state" / "private" / release_state.DATABASE
        with release_state.readonly_database(copied) as connection:
            self.assertEqual(connection.execute("SELECT value FROM records").fetchall(), [("keep",), ("wal data",)])
        self.assertFalse(copied.with_name(copied.name + "-wal").exists())
