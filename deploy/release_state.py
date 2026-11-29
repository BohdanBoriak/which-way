"""Checkpoint both WHICH WAY volumes while their application writers are stopped."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

PRIVATE = Path("/var/lib/which-way/private")
PUBLIC = Path("/var/lib/which-way/artifacts")
BACKUP = Path("/backup")
DATABASE = "incidents.sqlite3"
SQLITE_RUNTIME_FILES = {DATABASE + suffix for suffix in ("-wal", "-shm", "-journal")}
OWNER = 10001


def readonly_database(file: Path) -> sqlite3.Connection:
    return sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)


def verified_forecasts(database: Path, public: Path, *, allow_running: bool = False) -> list[str]:
    from app.forecasts.publisher import ForecastPublisher
    from app.forecasts.repository import ForecastRepository

    with closing(readonly_database(database)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity_check failed.")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("SQLite foreign_key_check failed.")
        if not allow_running and connection.execute("SELECT 1 FROM forecasts WHERE status = 'running'").fetchone() is not None:
            raise ValueError("A forecast is still running. Complete recovery before making or restoring a checkpoint.")
        invalid = connection.execute("""
            SELECT i.incident_id
            FROM incidents i LEFT JOIN forecasts f ON f.forecast_id = i.forecast_id
            WHERE i.status = 'active' AND (
                f.forecast_id IS NULL OR f.incident_id != i.incident_id OR f.scenario_id != i.scenario_id
                OR f.status != 'completed' OR f.integrity_failed_at IS NOT NULL
            )
        """).fetchone()
        if invalid:
            raise ValueError("An active incident does not point to its own verified, completed forecast.")
        if connection.execute("""
            SELECT 1 FROM forecasts f LEFT JOIN incidents i USING (incident_id)
            WHERE i.incident_id IS NULL OR f.scenario_id != i.scenario_id
        """).fetchone():
            raise ValueError("A persisted forecast does not match its incident scenario.")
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


def verified_application(private: Path, public: Path, *, allow_running: bool = False) -> list[str]:
    from app import scenarios as catalog

    database = private / DATABASE
    forecasts = verified_forecasts(database, public, allow_running=allow_running)
    scenarios = catalog.load_scenarios(private)
    with closing(readonly_database(database)) as connection:
        required = {row[0] for row in connection.execute("SELECT DISTINCT scenario_id FROM incidents")}
    required.update(file.stem for file in (private / "live_scenarios").glob("*.json"))
    if not required.issubset(scenarios):
        raise ValueError("Persisted live scenarios or incident scenario definitions cannot be loaded.")
    prepared = private / "prepared" / "emsr435" / "scenario.json"
    if prepared.is_file():
        definition = catalog.ScenarioDefinition.model_validate_json(prepared.read_bytes()).inputs
        if definition.scenario_id != getattr(catalog, "HISTORICAL_ID", "emsr435") or definition.scenario_type != "historical":
            raise ValueError("Prepared EMSR435 scenario has an unexpected identity.")
        for layer in (definition.terrain, definition.land_cover):
            if layer is not None:
                resource = (prepared.parent / layer.path).resolve()
                if not resource.is_relative_to(private.resolve()) or not resource.is_file():
                    raise ValueError("A prepared scenario resource is missing.")
    return forecasts


def entries(root: Path):
    info = root.lstat()
    if not (stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise ValueError("Checkpoint storage contains a link or unsupported file type.")
    yield root, info
    if stat.S_ISDIR(info.st_mode):
        for child in sorted(root.iterdir()):
            yield from entries(child)


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(private: Path, public: Path) -> dict:
    result = {}
    for namespace, root in (("private", private), ("public", public)):
        for path, info in entries(root):
            result[(Path(namespace) / path.relative_to(root)).as_posix()] = {
                "mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid, "gid": info.st_gid,
                "sha256": digest(path) if stat.S_ISREG(info.st_mode) else None,
            }
    return result


def set_metadata(path: Path, info):
    os.chown(path, info.st_uid, info.st_gid)
    path.chmod(stat.S_IMODE(info.st_mode))


def copy_volume(source: Path, target: Path, *, sqlite_backup: bool = False):
    directories = []
    for path, info in entries(source):
        relative = path.relative_to(source)
        destination = target / relative
        if stat.S_ISDIR(info.st_mode):
            destination.mkdir(exist_ok=True)
            directories.append((destination, info))
        elif sqlite_backup and relative == Path(DATABASE):
            snapshot_database(source, destination)
            set_metadata(destination, info)
        elif not (sqlite_backup and relative.parent == Path(".") and relative.name in SQLITE_RUNTIME_FILES):
            shutil.copyfile(path, destination)
            set_metadata(destination, info)
    for directory, info in reversed(directories):
        set_metadata(directory, info)


def snapshot_database(source: Path, target: Path):
    # A stopped database may retain a hot rollback journal or WAL. Replay it only in scratch.
    with TemporaryDirectory(prefix=".sqlite-", dir=target.parent) as temporary:
        current = source / DATABASE
        if any((source / name).exists() for name in SQLITE_RUNTIME_FILES):
            scratch = Path(temporary)
            shutil.copyfile(current, scratch / DATABASE)
            for name in SQLITE_RUNTIME_FILES - {DATABASE + "-shm"}:
                if (source / name).exists():
                    shutil.copyfile(source / name, scratch / name)
            database = sqlite3.connect(scratch / DATABASE)
        else:
            database = readonly_database(current)
        with closing(database) as original, closing(sqlite3.connect(target)) as output:
            original.backup(output)
            output.execute("PRAGMA journal_mode=DELETE")


def sync_tree(root: Path):
    for path, _ in reversed(list(entries(root))):
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def backup() -> int:
    if any(BACKUP.iterdir()):
        raise ValueError("Mount a new empty directory for the checkpoint.")
    with TemporaryDirectory(prefix=".checkpoint-", dir=BACKUP) as temporary:
        workspace = Path(temporary) / "state"
        workspace.mkdir()
        private, public = workspace / "private", workspace / "public"
        copy_volume(PRIVATE, private, sqlite_backup=True)
        copy_volume(PUBLIC, public)
        forecast_ids = verified_application(private, public, allow_running=True)
        receipt = json.dumps({"format": 2, "inventory": inventory(private, public)}, indent=2, sort_keys=True) + "\n"
        (workspace / "checksums.json").write_text(receipt, encoding="utf-8")
        sync_tree(workspace)
        workspace.rename(BACKUP / "state")
        descriptor = os.open(BACKUP, os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    return len(forecast_ids)


def verified_checkpoint() -> tuple[int, list[str]]:
    snapshot = BACKUP / "state"
    if snapshot.is_symlink() or (snapshot / "checksums.json").is_symlink():
        raise ValueError("Checkpoint paths cannot be linked.")
    names = {path.name for path in snapshot.iterdir()}
    stored = json.loads((snapshot / "checksums.json").read_bytes())
    if names == {"private", "public", "checksums.json"}:
        private, public = snapshot / "private", snapshot / "public"
        if stored != {"format": 2, "inventory": inventory(private, public)}:
            raise ValueError("Checkpoint file hashes or metadata do not match.")
        return 2, verified_application(private, public, allow_running=True)
    if names != {DATABASE, "forecasts", "checksums.json"}:
        raise ValueError("Unsupported checkpoint directory layout.")
    legacy = {path.relative_to(snapshot).as_posix(): digest(path) for path, info in entries(snapshot)
              if stat.S_ISREG(info.st_mode) and path != snapshot / "checksums.json"}
    if stored != legacy:
        raise ValueError("Checkpoint file hashes do not match.")
    database = snapshot / DATABASE
    forecast_ids = verified_forecasts(database, snapshot)
    if set(forecast_ids) != {path.name for path in (snapshot / "forecasts").iterdir()}:
        raise ValueError("Checkpoint directory set does not match its completed forecasts.")
    return 1, forecast_ids


def restore() -> int:
    if any(PRIVATE.iterdir()) or any(PUBLIC.iterdir()):
        raise ValueError("Restore only into a fresh project's empty volumes.")
    version, _ = verified_checkpoint()
    snapshot = BACKUP / "state"
    if version == 2:
        copy_volume(snapshot / "private", PRIVATE)
        copy_volume(snapshot / "public", PUBLIC)
        receipt = json.loads((snapshot / "checksums.json").read_bytes())
        if inventory(PRIVATE, PUBLIC) != receipt["inventory"]:
            raise ValueError("Restored volume content or metadata does not match the checkpoint.")
        sync_tree(PRIVATE)
        sync_tree(PUBLIC)
        return len(verified_application(PRIVATE, PUBLIC, allow_running=True))

    shutil.copy2(snapshot / DATABASE, PRIVATE / DATABASE)
    shutil.copytree(snapshot / "forecasts", PUBLIC / "forecasts")

    for path in (PRIVATE, PRIVATE / DATABASE):
        os.chown(path, OWNER, OWNER)
        path.chmod(0o700 if path.is_dir() else 0o600)
    for path in (PUBLIC, *PUBLIC.rglob("*")):
        os.chown(path, OWNER, OWNER)
        path.chmod(0o755 if path.is_dir() else 0o644)
    return len(verified_application(PRIVATE, PUBLIC))


def verify_candidate() -> int:
    forecasts = verified_application(PRIVATE, PUBLIC, allow_running=True)
    baseline = BACKUP / "state" / "private"
    if not baseline.is_dir():
        raise ValueError("Candidate validation requires a complete checkpoint.")
    with closing(readonly_database(baseline / DATABASE)) as before, closing(readonly_database(PRIVATE / DATABASE)) as after:
        incidents = "SELECT incident_id, scenario_id FROM incidents"
        completed = """SELECT forecast_id, incident_id, scenario_id FROM forecasts
                       WHERE status = 'completed' AND integrity_failed_at IS NULL"""
        if not all(set(before.execute(query)).issubset(after.execute(query)) for query in (incidents, completed)):
            raise ValueError("The candidate lost incidents or completed forecasts from the checkpoint.")
    live = (baseline / "live_scenarios").glob("*.json")
    if any(not (PRIVATE / "live_scenarios" / file.name).is_file() for file in live):
        raise ValueError("The candidate lost persisted live scenarios from the checkpoint.")
    return len(forecasts)


def estimate() -> None:
    # The source can still be active during preflight. Only inode sizes are inspected.
    sizes = [sum(max(info.st_size, info.st_blocks * 512) + 4096 for _, info in entries(root))
             for root in (PRIVATE, PUBLIC)]
    filesystems = []
    for root in (PRIVATE, PUBLIC):
        info = os.statvfs(root)
        filesystems.append({"device": root.stat().st_dev, "free": info.f_bavail * info.f_frsize})
    print(json.dumps({"sizes": sizes, "filesystems": filesystems, "database": (PRIVATE / DATABASE).stat().st_size}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("backup", "restore", "verify", "verify-candidate", "estimate"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.operation == "estimate":
            estimate()
            return
        if args.operation == "verify":
            version, forecasts = verified_checkpoint()
            kind = "complete persistent state" if version == 2 else "legacy SQLite and published forecasts only"
            print(f"verify: {kind}, {len(forecasts)} published forecast bundle(s)")
            return
        count = {"backup": backup, "restore": restore, "verify-candidate": verify_candidate}[args.operation]()
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"{args.operation} rejected: {error}\n")
    print(f"{args.operation}: verified application state and {count} published forecast bundle(s)")


if __name__ == "__main__":
    main()
