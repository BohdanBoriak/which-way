"""Bind a manual deployment to a successful publish-only run and its exact image pair."""

import argparse
import json
import os
import re
from pathlib import Path

from deploy.deploy_release import DIGEST, REPOS, SHA, VERSION


REPOSITORY = "BohdanBoriak/which-way"
WORKFLOW = ".github/workflows/release.yml"
RUN_ID = r"[1-9][0-9]{0,18}"


def select_mode(event, publish_only, publication_run_id, publication_run_attempt):
    if event == "push" and not (publication_run_id or publication_run_attempt):
        return "auto"
    if event == "workflow_dispatch":
        if publish_only == "true" and not (publication_run_id or publication_run_attempt):
            return "publish"
        if publish_only == "false" and all(re.fullmatch(RUN_ID, value)
                                           for value in (publication_run_id, publication_run_attempt)):
            return "deploy"
    raise ValueError("Choose publish-only without a run ID or attempt, or supply both to deploy a verified pair.")


def publication_attempt(run, expected_id, expected_attempt):
    if any(not re.fullmatch(RUN_ID, value) for value in (expected_id, expected_attempt)):
        raise ValueError("Expected a numeric publication run ID and attempt.")
    attempt = run.get("run_attempt")
    if (type(run.get("id")) is not int or run["id"] != int(expected_id) or run.get("path") != WORKFLOW
            or (run.get("repository") or {}).get("full_name") != REPOSITORY
            or (run.get("head_repository") or {}).get("full_name") != REPOSITORY
            or run.get("head_branch") != "main" or run.get("event") != "workflow_dispatch"
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or type(attempt) is not int or attempt != int(expected_attempt)):
        raise ValueError("Expected the specified successful manual Release attempt from this repository's main branch.")
    return attempt


def make_pair(revision, version, run_id, attempt, mode, backend, frontend):
    if (not re.fullmatch(SHA, revision) or not re.fullmatch(VERSION, version)
            or not re.fullmatch(RUN_ID, run_id) or type(attempt) is not int or attempt < 1
            or mode not in ("auto", "publish")
            or any(not re.fullmatch(DIGEST, value) for value in (backend, frontend))):
        raise ValueError("Invalid release pair identity.")
    return {
        "schema_version": 1,
        "revision": revision,
        "version": version,
        "run_id": int(run_id),
        "run_attempt": attempt,
        "mode": mode,
        "images": {role: f"{REPOS[role]}@{digest}" for role, digest in (("backend", backend), ("frontend", frontend))},
    }


def verify_pair(pair, run, revision, version, run_id, run_attempt):
    attempt = publication_attempt(run, run_id, run_attempt)
    images = pair.get("images")
    if (any(type(pair.get(field)) is not int for field in ("schema_version", "run_id", "run_attempt"))
            or not isinstance(images, dict) or set(images) != set(REPOS)):
        raise ValueError("The publication record has an invalid identity or image pair.")
    digests = {}
    for role, image in images.items():
        prefix = REPOS[role] + "@"
        if not isinstance(image, str) or not image.startswith(prefix):
            raise ValueError("The publication contains an unexpected image repository.")
        digests[role] = image.removeprefix(prefix)
    expected = make_pair(revision, version, run_id, attempt, "publish", **digests)
    if pair != expected:
        raise ValueError("The image pair does not match the requested revision, release version and publish-only run attempt.")
    return digests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    mode = subcommands.add_parser("mode")
    for argument in ("event", "publish_only", "run_id", "run_attempt"):
        mode.add_argument(argument)
    record = subcommands.add_parser("record")
    record.add_argument("path", type=Path)
    for argument in ("revision", "version", "mode", "backend", "frontend"):
        record.add_argument(argument)
    attempt = subcommands.add_parser("check-attempt")
    attempt.add_argument("run", type=Path)
    attempt.add_argument("run_id")
    attempt.add_argument("run_attempt")
    verify = subcommands.add_parser("verify")
    verify.add_argument("pair", type=Path)
    verify.add_argument("run", type=Path)
    for argument in ("revision", "version", "run_id", "run_attempt"):
        verify.add_argument(argument)
    args = parser.parse_args()

    try:
        if args.command == "mode":
            print(select_mode(args.event, args.publish_only, args.run_id, args.run_attempt))
        elif args.command == "record":
            pair = make_pair(args.revision, args.version, os.environ["GITHUB_RUN_ID"],
                             int(os.environ["GITHUB_RUN_ATTEMPT"]), args.mode, args.backend, args.frontend)
            args.path.write_text(json.dumps(pair, indent=2) + "\n", encoding="utf-8")
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                summary.write(f"## Published WHICH WAY image pair\n\nRevision: `{pair['revision']}`\n\n"
                              f"Version: `{pair['version']}` · Run: `{pair['run_id']}`"
                              f" · Attempt: `{pair['run_attempt']}` · Mode: `{pair['mode']}`\n\n")
                for role, ref in pair["images"].items():
                    summary.write(f"- {role}: `{ref}`\n")
        else:
            run = json.loads(args.run.read_bytes())
            if args.command == "check-attempt":
                publication_attempt(run, args.run_id, args.run_attempt)
            else:
                digests = verify_pair(json.loads(args.pair.read_bytes()), run, args.revision, args.version,
                                      args.run_id, args.run_attempt)
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                    for role, digest in digests.items():
                        output.write(f"{role}={digest}\n")
    except (ValueError, OSError, AttributeError) as error:
        parser.exit(1, f"Release binding failed: {error}\n")


if __name__ == "__main__":
    main()
