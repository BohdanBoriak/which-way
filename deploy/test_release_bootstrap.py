"""Offline regressions for private Git fetch and the release handoff."""

import json
import os
import shlex
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from deploy.deploy_release import BASE, GIT_FETCH_URL, REQUEST, SOURCE, Deployment, DeploymentError, Site
from deploy.release_binding import REPOSITORY, WORKFLOW, main, make_pair, publication_attempt, select_mode, verify_pair


BACKEND = "sha256:" + "a" * 64
FRONTEND = "sha256:" + "b" * 64
RUN_ID = "12345678"
ATTEMPT = "2"
VERSION = "v0.1.0"


@unittest.skipUnless(os.name == "posix", "OpenSSH file-mode checks run on POSIX")
class GitFetchTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="ww11-r1 ")
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        self.deployment = Deployment(Site(path, path, path, "test", 18153, "", ""))
        self.key, self.hosts = (path / name for name in ("github_deploy_ed25519", "github_known_hosts"))
        for file, mode in ((self.key, 0o600), (self.hosts, 0o644)):
            file.write_text("disposable test fixture only")
            file.chmod(mode)

    def test_fetch_uses_fixed_ssh_identity_and_first_parent_history(self):
        with patch.dict(os.environ, {"GIT_SSH_COMMAND": "implicit ssh", "SSH_AUTH_SOCK": "/implicit/agent"}), \
                patch("deploy.deploy_release.subprocess.run") as command:
            command.return_value.stdout = (BASE + "\n").encode()
            self.deployment.check_main(BASE)

        fetch, history = command.call_args_list
        self.assertEqual(fetch.args[0], ("git", f"--git-dir={self.deployment.git_dir}", "fetch", "--no-tags",
                                         "git@github.com:BohdanBoriak/which-way.git",
                                         "+refs/heads/main:refs/remotes/origin/main"))
        env = fetch.kwargs["env"]
        self.assertEqual(shlex.split(env["GIT_SSH_COMMAND"]), [
            "/usr/bin/ssh", "-F", "/dev/null", "-i", str(self.key),
            "-o", f"UserKnownHostsFile={self.hosts}", "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "IdentityAgent=none", "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=yes", "-o", "PreferredAuthentications=publickey", "-o", "ConnectTimeout=15",
        ])
        self.assertEqual(env["GIT_SSH_VARIANT"], "ssh")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(history.args[0][2:], ("log", "--first-parent", "--format=%H", "refs/remotes/origin/main"))
        self.assertIsNone(history.kwargs["env"])
        self.assertEqual(SOURCE, "https://github.com/BohdanBoriak/which-way")
        self.assertTrue(GIT_FETCH_URL.startswith("git@github.com:"))

    def test_unapproved_revision_fails_after_fetch(self):
        with patch("deploy.deploy_release.subprocess.run") as command:
            command.return_value.stdout = ("1" * 40 + "\n").encode()
            with self.assertRaisesRegex(DeploymentError, "approved main history"):
                self.deployment.check_main(BASE)

    def test_authentication_configuration_fails_before_network_access(self):
        cases = ((self.key, 0o644), (self.hosts, 0o664))
        for file, bad_mode in cases:
            with self.subTest(file=file.name):
                mode = file.stat().st_mode & 0o777
                file.chmod(bad_mode)
                with patch("deploy.deploy_release.subprocess.run") as command:
                    with self.assertRaisesRegex(DeploymentError, "Insecure GitHub SSH file"):
                        self.deployment.check_main(BASE)
                    command.assert_not_called()
                file.chmod(mode)
        with patch("deploy.deploy_release.os.geteuid", return_value=self.key.stat().st_uid + 1):
            with self.assertRaisesRegex(DeploymentError, "Insecure GitHub SSH file"):
                self.deployment.check_main(BASE)
        with patch("deploy.deploy_release.subprocess.run") as command:
            self.hosts.unlink()
            with self.assertRaisesRegex(DeploymentError, "Missing GitHub SSH file"):
                self.deployment.check_main(BASE)
            self.hosts.symlink_to(self.key)
            with self.assertRaisesRegex(DeploymentError, "Insecure GitHub SSH file"):
                self.deployment.check_main(BASE)
            command.assert_not_called()


class ReleaseBindingTest(unittest.TestCase):
    def setUp(self):
        self.run = {
            "id": int(RUN_ID), "run_attempt": 2, "path": WORKFLOW,
            "repository": {"full_name": REPOSITORY}, "head_repository": {"full_name": REPOSITORY},
            "head_branch": "main", "event": "workflow_dispatch", "status": "completed", "conclusion": "success",
        }
        self.pair = make_pair(BASE, VERSION, RUN_ID, 2, "publish", BACKEND, FRONTEND)

    def test_dispatch_modes_keep_publish_and_deploy_separate(self):
        self.assertEqual(select_mode("push", "", "", ""), "auto")
        self.assertEqual(select_mode("workflow_dispatch", "true", "", ""), "publish")
        self.assertEqual(select_mode("workflow_dispatch", "false", RUN_ID, ATTEMPT), "deploy")
        cases = (("true", RUN_ID, ""), ("true", "", ATTEMPT), ("false", "", ATTEMPT),
                 ("false", RUN_ID, ""), ("false", "1/2", ATTEMPT), ("false", RUN_ID, "0"))
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                select_mode("workflow_dispatch", *case)

    def test_validated_pair_produces_exact_restricted_request(self):
        digests = verify_pair(self.pair, self.run, BASE, VERSION, RUN_ID, ATTEMPT)
        self.assertEqual(digests, {"backend": BACKEND, "frontend": FRONTEND})
        request = f"deploy {BASE} {VERSION} {digests['backend']} {digests['frontend']}"
        self.assertEqual(REQUEST.fullmatch(request).groups(), (BASE, VERSION, BACKEND, FRONTEND))
        for modified in (request + " extra", request.replace(BACKEND, "latest"), request.replace(BASE, "main")):
            self.assertIsNone(REQUEST.fullmatch(modified))

    def test_rejects_wrong_revision_repositories_attempt_and_mutable_references(self):
        variants = (
            {"revision": "1" * 40}, {"version": "v0.2.0"}, {"run_attempt": 1}, {"mode": "auto"}, {"schema_version": True},
            {"images": {**self.pair["images"], "backend": "ghcr.io/unrelated/which-way-backend@" + BACKEND}},
            {"images": {**self.pair["images"], "frontend": "ghcr.io/bohdanboriak/which-way-frontend:latest"}},
        )
        for changes in variants:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify_pair({**self.pair, **changes}, self.run, BASE, VERSION, RUN_ID, ATTEMPT)

    def test_rejects_untrusted_unsuccessful_or_other_runs(self):
        for changes in ({"id": 1}, {"path": ".github/workflows/ci.yml"}, {"head_branch": "topic"},
                        {"event": "push"}, {"conclusion": "failed"}, {"status": "in_progress"}, {"run_attempt": 3},
                        {"head_repository": {"full_name": "fork/which-way"}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                publication_attempt({**self.run, **changes}, RUN_ID, ATTEMPT)

    def test_rerun_cannot_substitute_new_digests_for_reviewed_attempt(self):
        rerun = {**self.run, "run_attempt": 3}
        updated = make_pair(BASE, VERSION, RUN_ID, 3, "publish", "sha256:" + "c" * 64, FRONTEND)
        with self.assertRaises(ValueError):
            verify_pair(updated, rerun, BASE, VERSION, RUN_ID, ATTEMPT)
        self.assertEqual(verify_pair(self.pair, self.run, BASE, VERSION, RUN_ID, ATTEMPT)["backend"], BACKEND)

    def test_cli_records_summary_and_replays_the_same_pair(self):
        with TemporaryDirectory() as temp:
            pair, run, summary, outputs = (Path(temp) / file for file in ("pair.json", "run.json", "summary", "outputs"))
            run.write_text(json.dumps(self.run))
            env = {"GITHUB_RUN_ID": RUN_ID, "GITHUB_RUN_ATTEMPT": "2", "GITHUB_STEP_SUMMARY": str(summary),
                   "GITHUB_OUTPUT": str(outputs)}
            with patch.dict(os.environ, env), patch("sys.argv", ["release_binding", "record", str(pair), BASE,
                                                                  VERSION, "publish", BACKEND, FRONTEND]):
                main()
            self.assertEqual(json.loads(pair.read_text()), self.pair)
            for evidence in (BASE, *self.pair["images"].values()):
                self.assertIn(evidence, summary.read_text(encoding="utf-8"))
            with patch.dict(os.environ, env), patch("sys.argv", ["release_binding", "verify", str(pair), str(run),
                                                                  BASE, VERSION, RUN_ID, ATTEMPT]):
                main()
            self.assertEqual(outputs.read_text().splitlines(), [f"backend={BACKEND}", f"frontend={FRONTEND}"])


if __name__ == "__main__":
    unittest.main()
