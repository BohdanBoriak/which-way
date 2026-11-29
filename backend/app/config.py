import os
from math import isfinite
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


def public_artifacts_storage() -> Path:
    configured_path = os.environ.get("WHICH_WAY_PUBLIC_ARTIFACTS_DIR")
    if configured_path:
        return Path(configured_path).expanduser().absolute()

    container_path = Path("/var/lib/which-way/artifacts")
    if os.name != "nt" and container_path.is_dir():
        return container_path
    storage = private_storage()
    return storage.with_name(storage.name + "-artifacts")


def routing_margin_s() -> float:
    value = float(os.environ.get("WHICH_WAY_ROUTING_MARGIN_S", "60"))
    if not isfinite(value) or value < 0:
        raise ValueError("WHICH_WAY_ROUTING_MARGIN_S requires finite nonnegative seconds.")
    return value


def evacuation_preview_enabled() -> bool:
    value = os.environ.get("WHICH_WAY_EVACUATION_PREVIEW", "0")
    if value not in ("0", "1"):
        raise ValueError("WHICH_WAY_EVACUATION_PREVIEW must be 0 or 1.")
    return value == "1"


def live_fires_enabled() -> bool:
    value = os.environ.get("WHICH_WAY_LIVE_FIRES", "1")
    if value not in ("0", "1"):
        raise ValueError("WHICH_WAY_LIVE_FIRES must be 0 or 1.")
    return value == "1"


def route_attach_m() -> float:
    value = float(os.environ.get("WHICH_WAY_ROUTE_ATTACH_M", "1500"))
    if not isfinite(value) or not 0 <= value <= 5000:
        raise ValueError("WHICH_WAY_ROUTE_ATTACH_M requires metres from 0 to 5000.")
    return value


def location_search_radius_m() -> float:
    value = float(os.environ.get("WHICH_WAY_LOCATION_SEARCH_RADIUS_M", "20000"))
    if not isfinite(value) or not 1000 <= value <= 100000:
        raise ValueError("WHICH_WAY_LOCATION_SEARCH_RADIUS_M requires metres from 1000 to 100000.")
    return value


def walk_max_m() -> float:
    """Longest walking route (metres) the backend offers before advising that driving may be needed."""
    value = float(os.environ.get("WHICH_WAY_WALK_MAX_M", "5000"))
    if not isfinite(value) or not 500 <= value <= 20000:
        raise ValueError("WHICH_WAY_WALK_MAX_M requires metres from 500 to 20000.")
    return value


def walk_min_fire_m() -> float:
    """Smallest distance (metres) from the fire for a walking safe point."""
    value = float(os.environ.get("WHICH_WAY_WALK_MIN_FIRE_M", "1000"))
    if not isfinite(value) or not 0 <= value <= 20000:
        raise ValueError("WHICH_WAY_WALK_MIN_FIRE_M requires metres from 0 to 20000.")
    return value
