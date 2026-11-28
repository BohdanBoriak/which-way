"""Checkpoint demo SQLite and its verified, published forecast bundles while the backend is stopped."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from app.forecasts.publisher import ForecastPublisher
from app.forecasts.repository import ForecastRepository


PRIVATE = Path("/var/lib/which-way/private")
PUBLIC = Path("/var/lib/which-way/artifacts")
BACKUP = Path("/backup")
DATABASE = "incidents.sqlite3"
OWNER = 10001


def readonly_database(file: Path) -> sqlite3.Connection:
    return sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)


def verified_forecasts(database: Path, public: Path) -> list[str]:
    with closing(readonly_database(database)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity_check failed.")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("SQLite foreign_key_check failed.")
        if connection.execute("SELECT 1 FROM forecasts WHERE status = 'running'").fetchone() is not None:
            raise ValueError("A forecast is still running. Complete recovery before making or restoring a checkpoint.")
        invalid = connection.execute("""
            SELECT i.incident_id
            FROM incidents i LEFT JOIN forecasts f ON f.forecast_id = i.forecast_id
            WHERE i.status = 'active' AND (
                f.forecast_id IS NULL OR f.incident_id != i.incident_id
                OR f.status != 'completed' OR f.integrity_failed_at IS NOT NULL
            )
        """).fetchone()
        if invalid:
            raise ValueError("An active incident does not point to its own verified, completed forecast.")
        rows = connection.execute("""
            SELECT forecast_id, receipt_json FROM forecasts
            WHERE status = 'completed' AND integrity_failed_at IS NULL ORDER BY forecast_id
        """).fetchall()
    publisher = ForecastPublisher(public)
    repository = ForecastRepository(database)
    for forecast_id, receipt in rows:
        if not publisher.verified(forecast_id, receipt) or not repository.road_clock_intact(forecast_id):
            raise ValueError(f"Forecast {forecast_id} does not match its publication receipt or sealed Road Clock.")
    return [forecast_id for forecast_id, _ in rows]


def checksums(root: Path) -> dict[str, str]:
    found = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError("Checkpoint files and directories must be regular, non-linked paths.")
        if not path.is_dir() and not path.is_file():
            raise ValueError("Checkpoint contains an unsupported file type.")
        if path.is_file() and path != root / "checksums.json":
            with path.open("rb") as stream:
                found[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return found


def backup() -> int:
    if any(BACKUP.iterdir()):
        raise ValueError("Mount a new empty directory for the checkpoint.")
    with TemporaryDirectory(prefix=".checkpoint-", dir=BACKUP) as temporary:
        workspace = Path(temporary) / "state"
        workspace.mkdir()
        database = workspace / DATABASE
        with closing(readonly_database(PRIVATE / DATABASE)) as source, closing(sqlite3.connect(database)) as target:
            source.backup(target)
        forecast_ids = verified_forecasts(database, PUBLIC)
        (workspace / "forecasts").mkdir()
        for forecast_id in forecast_ids:
            shutil.copytree(PUBLIC / "forecasts" / forecast_id, workspace / "forecasts" / forecast_id, symlinks=True)
        verified_forecasts(database, workspace)
        receipt = json.dumps(checksums(workspace), indent=2, sort_keys=True) + "\n"
        (workspace / "checksums.json").write_text(receipt, encoding="utf-8")
        workspace.rename(BACKUP / "state")
    return len(forecast_ids)


def verified_checkpoint() -> list[str]:
    snapshot = BACKUP / "state"
    if snapshot.is_symlink() or {path.name for path in snapshot.iterdir()} != {DATABASE, "forecasts", "checksums.json"}:
        raise ValueError("Checkpoint must contain exactly the database, forecast directory and checksum receipt.")
    stored = json.loads((snapshot / "checksums.json").read_bytes())
    if stored != checksums(snapshot):
        raise ValueError("Checkpoint file hashes do not match.")
    database = snapshot / DATABASE
    forecast_ids = verified_forecasts(database, snapshot)
    if set(forecast_ids) != {path.name for path in (snapshot / "forecasts").iterdir()}:
        raise ValueError("Checkpoint directory set does not match its completed forecasts.")
    return forecast_ids


def restore() -> int:
    if any(PRIVATE.iterdir()) or any(PUBLIC.iterdir()):
        raise ValueError("Restore only into a fresh project's empty volumes.")
    verified_checkpoint()
    snapshot = BACKUP / "state"
    shutil.copy2(snapshot / DATABASE, PRIVATE / DATABASE)
    shutil.copytree(snapshot / "forecasts", PUBLIC / "forecasts")

    for path in (PRIVATE, PRIVATE / DATABASE):
        os.chown(path, OWNER, OWNER)
        path.chmod(0o700 if path.is_dir() else 0o600)
    for path in (PUBLIC, *PUBLIC.rglob("*")):
        os.chown(path, OWNER, OWNER)
        path.chmod(0o755 if path.is_dir() else 0o644)
    return len(verified_forecasts(PRIVATE / DATABASE, PUBLIC))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore", "verify"))
    args = parser.parse_args()
    os.umask(0o077)
    operation = {
        "backup": backup, "restore": restore,
        "verify": lambda: len(verified_checkpoint()),
    }[args.operation]
    try:
        count = operation()
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"{args.operation} rejected: {error}\n")
    print(f"{args.operation}: verified SQLite and {count} published forecast bundle(s)")


if __name__ == "__main__":
    main()
