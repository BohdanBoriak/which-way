import os
from pathlib import Path


def private_storage() -> Path:
    configured_path = os.environ.get("WHICH_WAY_PRIVATE_DIR")
    if configured_path:
        return Path(configured_path).expanduser().resolve()

    container_path = Path("/var/lib/which-way/private")
    if os.name != "nt" and container_path.is_dir():
        return container_path

    state_home = os.environ.get("LOCALAPPDATA" if os.name == "nt" else "XDG_STATE_HOME")
    return (Path(state_home) if state_home else Path.home() / ".local" / "state") / "which-way"
