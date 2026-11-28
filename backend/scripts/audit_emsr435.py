"""Read-only readiness audit of the already prepared EMSR435 Monit03 materials."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from pydantic import TypeAdapter
from shapely import is_valid_reason
from shapely.geometry import shape

from app.config import private_storage
from app.engines.detection import DetectionError, validate_observation_geometry
from app.engines.forecast import InvalidWindCoverage, _require_wind_coverage
from app.geodata import copernicus
from app.geodata.cache import Download
from app.geodata.models import Observation, SourceMetadata
from app.scenarios import load_scenarios


def audit(storage: Path) -> dict:
    bundle = storage / "prepared" / "emsr435"
    archive = storage / "raw" / "emsr435" / "monit03.zip"
    archive_record = archive.with_suffix(".zip.download.json")
    candidate_path = bundle / "candidate.json"
    prepared_path = bundle / "observations.json"
    files = (archive, archive_record, candidate_path, prepared_path)
    result = {
        "status": "NOT VALIDATED",
        "scenario_file_present": (bundle / "scenario.json").is_file(),
        "prepared_files": sorted(path.name for path in bundle.iterdir() if path.is_file()) if bundle.is_dir() else [],
        "missing_required_audit_files": [path.name for path in files if not path.is_file()],
    }
    if result["missing_required_audit_files"]:
        return result

    download = Download(**json.loads(archive_record.read_bytes()))
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if not (
        digest == download.sha256 == copernicus.VECTOR_SHA256
        and archive.stat().st_size == download.size_bytes == copernicus.VECTOR_SIZE
        and download.url == copernicus.VECTOR_URL
    ):
        return {**result, "archive_verified": False}

    source, parsed = copernicus.read_fire_data(archive, download)
    candidate = json.loads(candidate_path.read_bytes())
    prepared = TypeAdapter(tuple[Observation, ...]).validate_json(prepared_path.read_bytes())
    candidate_source = next(item for item in candidate["sources"] if item["source_id"] == source.source_id)
    problems = {}
    for observation in parsed:
        try:
            validate_observation_geometry(observation, tuple(candidate["bounds"]), source.coverage)
        except DetectionError as error:
            geometry = shape(observation.geometry.model_dump(mode="json"))
            problems[observation.observation_id] = {
                "error_code": error.code, "reason": is_valid_reason(geometry).split("[", 1)[0],
            }

    scenario = load_scenarios(storage).get("scenario_emsr435")
    wind_coverage_verified = False
    if scenario is not None:
        inputs = scenario.inputs
        wind_source = next(item for item in inputs.sources if item.source_id == inputs.wind.source_id)
        try:
            _require_wind_coverage(wind_source, inputs.bounds)
        except InvalidWindCoverage:
            pass
        else:
            wind_coverage_verified = (
                wind_source.available_by(inputs.forecast_reference_time)
                and inputs.wind.valid_at == inputs.forecast_reference_time
            )
    return {
        **result, "archive_verified": True, "archive_sha256": digest, "archive_bytes": archive.stat().st_size,
        "prepared_observations_match": parsed == prepared,
        "candidate_source_matches": source == SourceMetadata.model_validate(candidate_source),
        "candidate_ready_for_model": candidate["ready_for_model"], "provenance": source.provenance,
        "source_acquired_at": source.observed_at.isoformat(), "source_available_at": source.available_at,
        "observations_without_verified_receive_time": sum(item.received_at is None for item in parsed),
        "observation_counts": dict(Counter(item.observation_type for item in parsed)),
        "geometry_issues": problems, "catalog_admits_emsr435": scenario is not None,
        "wind_coverage_and_cutoff_verified": wind_coverage_verified,
        "candidate_declared_missing_inputs": candidate["missing_inputs"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage", type=Path, default=private_storage())
    args = parser.parse_args()
    print(json.dumps(audit(args.storage), indent=2, default=str))


if __name__ == "__main__":
    main()
