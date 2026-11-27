# Geospatial inputs

## Storage and preparation

The backend uses `/var/lib/which-way/private` in Docker. On Windows it defaults to `%LOCALAPPDATA%\which-way`. Set `WHICH_WAY_PRIVATE_DIR` to use another dedicated directory. It contains `incidents.sqlite3`, `raw/` for downloaded inputs, and `prepared/` for validated local files. The FastAPI startup path uses local files only.

From `backend/` with the development virtual environment installed:

```powershell
.\.venv\Scripts\python.exe -m app.geodata.prepare demo
.\.venv\Scripts\python.exe -m app.geodata.prepare emsr435
```

The demo command exports the built-in scenario for inspection. The EMSR435 command downloads the pinned Copernicus archive, verifies its size and SHA-256, and prepares observations and the source land-use layer. Run the following commands to also prepare roads from the 500 MiB Geofabrik OSM archive:

```powershell
.\.venv\Scripts\python.exe -m pip install 'osmium==4.3.2' 'pyproj==3.8.0'
.\.venv\Scripts\python.exe -m app.geodata.prepare emsr435 --download-roads
```

These two libraries are used for offline PBF extraction and projected road lengths. The API can run without them. The first road extraction scans the country-sized PBF and can take several minutes. Subsequent runs verify the raw file and reuse the prepared graph. The candidate output is `prepared/emsr435/candidate.json`, alongside observations and the available OSM graph.

## Scenario readiness

`scenario_demo_01` provides a WGS84 bounding box, a synthetic ignition, wind at the reference time, synthetic directed roads, a demonstration start, and a demonstration destination. The metric CRS is WGS84 / UTM zone 35N. This scenario supports deterministic integration tests.

EMSR435 AOI01 is the historical candidate because Delineation Monit03 includes individually mapped active flames and separate accumulated affected polygons. The source map records a SPOT7 acquisition on April 23, 2020 at 09:04 UTC. The activation page reports delivery at 18:53:07 on that date and leaves the offset implicit. The importer records this evidence and leaves availability unset. It retains the co-delivered land-use polygons in a private candidate file. [Copernicus activation](https://mapping.emergency.copernicus.eu/activations/EMSR435/) · [Product map](https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR435/EMSR435_AOI01_DEL_MONIT03_r1_RTP01_v1.pdf)

The road importer uses a January 2020 OSM snapshot, with an archive modification timestamp of February 19, 2020. It records the latest edit timestamp among the graph's ways and nodes. It uses UTM zone 36N for segment lengths. Each consecutive in-bounds OSM node pair yields one or two directed edges according to the tags. Explicit access restrictions, conditional rules, and unverified barriers are excluded conservatively. Each edge retains access and speed tags and uses a road-class speed assumption capped by numeric OSM speed limits. The source snapshot predates the fire by several months. The graph omits turn relations, temporary closures, and road segments crossing the bounding box boundary. [Geofabrik Ukraine archives](https://download.geofabrik.de/europe/ukraine/index.html)

The verified run prepared 8 active-flame points, 7 accumulated burned-area features, and 838 land-use features. The pinned OSM archive yielded 5,382 nodes and 11,123 directed driving edges within the EMSR435 bounding box.

The historical candidate still needs confirmed UTC availability of the fire product and wind covering the area with documented cutoff eligibility. Archived operational NCEP GFS forecasts are a candidate for wind. The DEM remains optional. Copernicus DEM GLO-30 is a candidate for terrain, subject to release-date and access verification. SRTM 1 Arc-Second Global is a pre-event alternative. [NCEP GFS archive](https://gdex.ucar.edu/datasets/d084001/) · [Copernicus DEM](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM.html) · [USGS SRTM](https://www.usgs.gov/centers/eros/science/usgs-eros-archive-digital-elevation-shuttle-radar-topography-mission-srtm-1)

## Shared engine input

`app.scenarios.load_hazard_inputs(scenario_id, storage)` returns validated `HazardInputs` with bounds, metric CRS, forecast reference time, observations, wind, a directed road graph, optional terrain and land-cover files, and source metadata. Detection, Forecast, and Planner can consume their relevant inputs through typed Python interfaces. These models are independent of FastAPI and SQLite. The loader raises `FileNotFoundError` when the requested bundle is unavailable. [Engine responsibilities](ARCHITECTURE.md#backend-responsibilities)

The API loads the catalog at startup. A historical bundle is listed when `prepared/emsr435/scenario.json` exists and passes validation. Every required source needs verified availability by the reference time. Historical observations preserve their own acquisition and availability times and cannot use synthetic values. Keep a thermal anomaly, an active fire observation, and a burned area as separate observation types.
