import json
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

from pydantic import TypeAdapter

from app.geodata.cache import Download
from app.geodata.models import Bounds, MultiPolygon, Observation, Point, Polygon, SourceMetadata


ACTIVATION_URL = "https://mapping.emergency.copernicus.eu/activations/EMSR435/"
PRODUCT = "EMSR435_AOI01_DEL_MONIT03_r1_RTP01_v1"
VECTOR_URL = (
    "https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR435/"
    f"{PRODUCT}_vector.zip"
)
VECTOR_SIZE = 7_022_025
VECTOR_SHA256 = "159f3399fb410277be8c7780a8e91d7c55731dab20704579899be497e44f8422"
SOURCE_ID = "copernicus_emsr435_monit03"
OBSERVED_AT = datetime.fromisoformat("2020-04-23T09:04:00Z")
DISPLAYED_DELIVERY = "2020-04-23 18:53:07"
METRIC_CRS = "EPSG:32636"


def read_fire_data(path: Path, download: Download) -> tuple[SourceMetadata, tuple[Observation, ...]]:
    def layer(archive: ZipFile, name: str) -> list[dict]:
        member = f"EMSR435_AOI01_DEL_MONIT03_{name}_r1_v1.json"
        document = json.loads(archive.read(member))
        if (
            document["type"] != "FeatureCollection"
            or document["crs"]["properties"]["name"] != "urn:ogc:def:crs:OGC:1.3:CRS84"
        ):
            raise ValueError(f"Unexpected CRS or geometry collection in {member}")
        return document["features"]

    with ZipFile(path) as archive:
        area = layer(archive, "areaOfInterestA")
        polygon = TypeAdapter(Polygon | MultiPolygon).validate_python(area[0]["geometry"])
        polygons = (polygon.coordinates,) if isinstance(polygon, Polygon) else polygon.coordinates
        lon, lat = zip(*(point for part in polygons for ring in part for point in ring))
        bounds: Bounds = (min(lon), min(lat), max(lon), max(lat))
        observations = []
        for number, feature in enumerate(layer(archive, "observedEventP"), 1):
            if feature["properties"].get("notation") == "Active Flames":
                observations.append(
                    Observation(
                        observation_id=f"emsr435_flame_{number}",
                        source_id=SOURCE_ID,
                        observed_at=OBSERVED_AT,
                        observation_type="active_fire",
                        provenance="observed",
                        geometry=Point.model_validate(feature["geometry"]),
                    )
                )
        affected_geometry = TypeAdapter(Polygon | MultiPolygon)
        for number, feature in enumerate(layer(archive, "observedEventA"), 1):
            if feature["properties"].get("event_type") == "8-Wildfire":
                observations.append(
                    Observation(
                        observation_id=f"emsr435_burned_{number}",
                        source_id=SOURCE_ID,
                        observed_at=OBSERVED_AT,
                        observation_type="burned_area",
                        provenance="observed",
                        geometry=affected_geometry.validate_python(feature["geometry"]),
                    )
                )
    if not any(item.observation_type == "active_fire" for item in observations):
        raise ValueError("EMSR435 monitoring product has no usable active-flame points")

    source = SourceMetadata(
        source_id=SOURCE_ID,
        name="Copernicus Emergency Management Service",
        dataset_reference=PRODUCT,
        provenance="observed",
        source_url=download.url,
        observed_at=OBSERVED_AT,
        downloaded_at=download.downloaded_at,
        sha256=download.sha256,
        availability_evidence=f"{ACTIVATION_URL} displays {DISPLAYED_DELIVERY} without a time zone.",
        coverage=bounds,
        crs="OGC:CRS84",
        attribution="Copernicus Emergency Management Service (© 2020 European Union), EMSR435 AOI01: Delineation Monit03",
        limitations=(
            "The source does not establish an exact UTC delivery timestamp for the product.",
            "Flame locations were photo-interpreted from SPOT7 imagery and are neither thermal anomalies nor ignition times.",
            "Burned polygons cumulate affected areas and are separate from active flame observations.",
        ),
    )
    return source, tuple(observations)
