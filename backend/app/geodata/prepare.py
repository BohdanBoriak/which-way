import argparse
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from app.config import private_storage
from app.geodata import copernicus, osm
from app.geodata.cache import fetch, write_json
from app.geodata.models import RoadNetwork, SourceMetadata
from app.scenarios import load_demo


def prepare_demo(storage: Path) -> Path:
    demo = load_demo()
    destination = storage / "prepared" / demo.inputs.scenario_id / "scenario.json"
    write_json(destination, demo.model_dump(mode="json"))
    return destination


def prepare_emsr435(storage: Path, *, download_roads: bool = False) -> Path:
    raw = storage / "raw" / "emsr435"
    destination = storage / "prepared" / "emsr435"
    vector_path = raw / "monit03.zip"
    vector = fetch(
        copernicus.VECTOR_URL, vector_path, size=copernicus.VECTOR_SIZE, sha256=copernicus.VECTOR_SHA256
    )
    source, observations = copernicus.read_fire_data(vector_path, vector)
    write_json(destination / "observations.json", [obs.model_dump(mode="json") for obs in observations])

    with ZipFile(vector_path) as archive:
        land_use = json.loads(archive.read("EMSR435_AOI01_DEL_MONIT03_naturalLandUseA_r1_v1.json"))
    if land_use["crs"]["properties"]["name"] != "urn:ogc:def:crs:OGC:1.3:CRS84":
        raise ValueError("Unexpected CRS in the Copernicus land-use layer")
    write_json(
        destination / "land-use.geojson",
        {"type": "FeatureCollection", "features": land_use["features"]},
    )

    missing = [
        "Earliest confirmed UTC availability for the Copernicus observations",
        "Historical wind covering the AOI, with verified availability by the forecast cutoff",
    ]
    sources = [source.model_dump(mode="json")]
    pbf_path = raw / "ukraine-200101.osm.pbf"
    if download_roads or pbf_path.is_file():
        pbf = fetch(osm.ARCHIVE_URL, pbf_path, size=osm.ARCHIVE_SIZE, sha256=osm.ARCHIVE_SHA256)
        road_source_path = destination / "roads.source.json"
        road_path = destination / "roads.json"
        # The checked PBF is immutable. Reuse the extracted graph when its source matches.
        try:
            road_source = SourceMetadata.model_validate_json(road_source_path.read_bytes())
            if road_source.sha256 != pbf.sha256 or road_source.coverage != source.coverage:
                raise ValueError("Prepared roads do not match the source or area")
            RoadNetwork.model_validate_json(road_path.read_bytes())
        except (OSError, ValueError):
            road_source, roads = osm.read_historical_roads(pbf_path, pbf, source.coverage, copernicus.METRIC_CRS)
            write_json(road_path, roads.model_dump(mode="json"))
            write_json(road_source_path, road_source.model_dump(mode="json"))
        sources.append(road_source.model_dump(mode="json"))
    else:
        missing.append("Historical driving graph; run with --download-roads to prepare the Geofabrik snapshot")

    report = destination / "candidate.json"
    write_json(
        report,
        {
            "scenario_id": "emsr435",
            "scenario_type": "historical",
            "ready_for_model": False,
            "bounds": source.coverage,
            "metric_crs": copernicus.METRIC_CRS,
            "sources": sources,
            "missing_inputs": missing,
            "optional_layers": {
                "land_use": {
                    "path": "land-use.geojson",
                    "source_id": source.source_id,
                    "crs": "OGC:CRS84",
                    "format": "geojson",
                    "limitations": ["Compiled reference land use. Classes are not a calibrated fuel model."],
                },
                "terrain": None,
            },
        },
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare private WHICH WAY geospatial inputs.")
    parser.add_argument("scenario", choices=("demo", "emsr435"))
    parser.add_argument("--download-roads", action="store_true", help="Download the historical OSM PBF (500 MiB).")
    args = parser.parse_args()
    if args.download_roads and args.scenario != "emsr435":
        parser.error("--download-roads applies to emsr435")
    try:
        storage = private_storage()
        if args.scenario == "demo":
            output = prepare_demo(storage)
        else:
            output = prepare_emsr435(storage, download_roads=args.download_roads)
    except (OSError, ValueError, RuntimeError, ImportError, BadZipFile) as error:
        parser.exit(1, f"Preparation failed: {error}\n")
    print(output)


if __name__ == "__main__":
    main()
