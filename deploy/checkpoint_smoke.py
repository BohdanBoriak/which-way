"""Test-only access to checkpoints written by the container's root user."""

import subprocess
from pathlib import Path


CHECKPOINT_OPERATION = """
import json
import shutil
import subprocess
import sys
from pathlib import Path

checkpoint = Path("/backup")
receipt = checkpoint / "state" / "checksums.json"
operation = sys.argv[1]

if operation == "reject-corruption":
    original = receipt.read_bytes()
    try:
        receipt.write_bytes(b"{}")
        result = subprocess.run(
            [sys.executable, "/ops/release_state.py", "verify"], capture_output=True, text=True,
        )
        assert result.returncode == 1 and "Checkpoint file hashes" in result.stderr, result
    finally:
        receipt.write_bytes(original)
elif operation == "assert-receipt":
    assert receipt.is_file() and not receipt.is_symlink(), receipt
    body = json.loads(receipt.read_bytes())
    assert body["format"] == 2 and {"private", "public", "private/incidents.sqlite3"} <= body["inventory"].keys()
elif operation == "clean":
    for child in (checkpoint / "state", *checkpoint.glob(".checkpoint-*")):
        if child.is_symlink():
            child.unlink()
        elif child.exists():
            shutil.rmtree(child)
else:
    raise ValueError(f"Unexpected checkpoint smoke operation: {operation}")
"""


def checkpoint_operation(image: str, checkpoint: Path, operation: str) -> None:
    """Mount only one disposable checkpoint and optionally the read-only verifier."""
    read_only = ",readonly" if operation == "assert-receipt" else ""
    mounts = ["--mount", f"type=bind,source={checkpoint.resolve(strict=True)},target=/backup{read_only}"]
    if operation == "reject-corruption":
        verifier = Path(__file__).with_name("release_state.py").resolve()
        mounts.extend(("--mount", f"type=bind,source={verifier},target=/ops/release_state.py,readonly"))

    subprocess.run(
        ["docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only", "--user", "0:0",
         "--security-opt", "no-new-privileges", *mounts,
         "--entrypoint", "python", image, "-c", CHECKPOINT_OPERATION, operation],
        check=True,
    )
