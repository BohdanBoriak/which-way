"""Compare the bundled EMSR435 forecast with the later Copernicus EMS Monit04 burned-area delineation.

    python -m scripts.validate_emsr435 --cache <scratch dir>

Monit04 adds a SPOT-6/7 acquisition on 2020-04-28T08:27:07Z, about 109.5 h after the forecast reference time.
The forecast engine is limited to a 24 h horizon, so the comparison is a time-mismatched upper-horizon check:
the 24 h modeled growth versus the growth observed by Monit04. Both are measured outside the Monit03 burned area.
"""

import argparse
import json
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from shapely import union_all
from shapely.geometry import box, shape
from shapely.ops import transform

from app.engines.contracts import ForecastConfig
from app.engines.detection import detect
from app.engines.forecast import forecast
from app.engines.forecast_spatial import MetricDomain
from app.geodata.cache import fetch
from app.scenarios import load_bundled_historical


MONIT04_URL = (
    "https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR435/"
    "EMSR435_AOI01_DEL_MONIT04_r1_RTP01_v1_vector.zip"
)
MONIT04_SIZE = 7_841_595
MONIT04_SHA256 = "c6ca01a1e4b06580239927e4c17c3250a8c9128d8bdf9c5269d4ea20f6fba39c"
MONIT04_ACQUIRED = datetime.fromisoformat("2020-04-28T08:27:07Z")
HORIZON_S = 86_400


def _burned(archive: Path) -> list:
    with ZipFile(archive) as zipped:
        document = json.loads(zipped.read("EMSR435_AOI01_DEL_MONIT04_observedEventA_r1_v1.json"))
    return [shape(item["geometry"]) for item in document["features"] if item["properties"].get("event_type") == "8-Wildfire"]


def validate(cache: Path) -> dict:
    scenario = load_bundled_historical()
    inputs = scenario.inputs
    archive = cache / "monit04.zip"
    fetch(MONIT04_URL, archive, size=MONIT04_SIZE, sha256=MONIT04_SHA256)
    domain = MetricDomain(inputs.metric_crs, inputs.bounds)
    project = lambda geometry: transform(lambda x, y, z=None: domain.forward.transform(x, y), geometry)  # noqa: E731
    window = box(*inputs.bounds)

    before = union_all([
        project(shape(item.geometry.model_dump(mode="json")))
        for item in inputs.observations if item.observation_type == "burned_area"
    ])
    after = union_all([project(geometry.buffer(0).intersection(window)) for geometry in _burned(archive)])
    observed_growth = after.difference(before)

    initial = next(item for item in inputs.observations if item.observation_type == "active_fire")
    config = ForecastConfig(inputs.forecast_reference_time, HORIZON_S, 3600)
    result = forecast(detect(inputs, initial, config.reference_time), inputs, config)
    rows = []
    for frame in result.frames:
        if frame.offset_s not in (3 * 3600, 6 * 3600, 12 * 3600, 24 * 3600) or frame.geometry is None:
            continue
        modeled = project(shape(frame.geometry.model_dump(mode="json")))
        modeled_growth = modeled.difference(before)
        overlap = modeled_growth.intersection(observed_growth).area
        union = modeled_growth.union(observed_growth).area
        rows.append({
            "offset_h": frame.offset_s / 3600,
            "modeled_total_ha": round(modeled.area / 1e4, 1),
            "modeled_growth_outside_monit03_ha": round(modeled_growth.area / 1e4, 1),
            "overlap_with_observed_growth_ha": round(overlap / 1e4, 2),
            "iou_growth": round(overlap / union, 4) if union else None,
            "observed_growth_detected_fraction": round(overlap / observed_growth.area, 4) if observed_growth.area else None,
        })
    centroid = observed_growth.centroid if not observed_growth.is_empty else None
    arrival = result.arrival_field.sample(centroid.x, centroid.y) if centroid is not None else None
    gap_h = (MONIT04_ACQUIRED - inputs.forecast_reference_time).total_seconds() / 3600
    return {
        "reference_time": inputs.forecast_reference_time.isoformat(),
        "monit04_acquired": MONIT04_ACQUIRED.isoformat(),
        "held_out_gap_h": round(gap_h, 2),
        "rates_m_s": [result.metadata.rates.head_m_s, result.metadata.rates.back_m_s, result.metadata.rates.transverse_m_s],
        "wind": [inputs.wind.wind_speed_m_s, inputs.wind.wind_from_deg],
        "monit03_burned_ha": round(before.area / 1e4, 1),
        "monit04_burned_ha": round(after.area / 1e4, 1),
        "observed_growth_ha": round(observed_growth.area / 1e4, 2),
        "observed_growth_bounds_m": [round(value) for value in observed_growth.bounds] if not observed_growth.is_empty else None,
        "frames": rows,
        "modeled_arrival_at_observed_growth_centroid_h": (
            round(arrival.offset_s / 3600, 2) if hasattr(arrival, "offset_s") else str(arrival)
        ),
        "arrival_error_bound": (
            f"observed arrival lies in (0, {gap_h:.1f}] h; a modeled arrival inside that interval has no measurable error bound"
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(validate(args.cache), indent=2))


if __name__ == "__main__":
    main()
