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

The private `prepare` candidate still lacks confirmed UTC availability of the fire product and verified real-time wind; the bundled replay below resolves both with documented assumptions instead. Archived operational NCEP GFS forecasts are a candidate for wind. The DEM remains optional. Copernicus DEM GLO-30 is a candidate for terrain, subject to release-date and access verification. SRTM 1 Arc-Second Global is a pre-event alternative. [NCEP GFS archive](https://gdex.ucar.edu/datasets/d084001/) · [Copernicus DEM](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM.html) · [USGS SRTM](https://www.usgs.gov/centers/eros/science/usgs-eros-archive-digital-elevation-shuttle-radar-topography-mission-srtm-1)

## Bundled historical replay `scenario_emsr435`

`backend/app/geodata/emsr435/scenario.json` (about 0.9 MB) ships as package data in the wheel and Docker image and is loaded by `app.scenarios.load_bundled_historical()`. It is a historical replay of the Chornobyl exclusion zone wildfire, built with real EU and open inputs. Rebuild it from `backend/`. Downloads are cached with their SHA-256 in the cache directory, outside the repository:

```powershell
python -m scripts.build_emsr435 --cache <scratch>\emsr435
python -m scripts.validate_emsr435 --cache <scratch>\emsr435
```

| Input | Source and exact reference | Time |
| --- | --- | --- |
| Active flames (8 points) and burned areas (7 polygons) | Copernicus EMS EMSR435 AOI01 Delineation Monit03, `EMSR435_AOI01_DEL_MONIT03_r1_RTP01_v1_vector.zip`, SHA-256 `159f3399…8422`, SPOT-6/7 photo-interpretation | acquired 2020-04-23T09:04Z |
| Roads (742 nodes, 1,800 directed edges) | OpenStreetMap via Overpass API attic query `[date:"2020-04-23T19:00:00Z"]`, highway classes of `osm.DEFAULT_SPEED_KPH` | map state at 2020-04-23T19:00Z |
| Wind (2.81 m/s from 274°) | ERA5 hourly 10 m wind via the Open-Meteo historical archive (`models=era5`), requested at 51.415 N 30.24 E. CC BY 4.0, Copernicus Climate Change Service | valid 2020-04-23T19:00Z |
| Destinations | Leliv checkpoint (OSM node 2828280203), Prypiat (place=town 127835001), Chornobyl-2 (locality 5006767602), snapped to the nearest graph node (14 m, 80 m, 204 m) | same attic state |

Processing: the scenario is cropped at 30.0 E because AOI01 starts at 29.970 E, outside UTM zone 36N (EPSG:32636). `emsr435_burned_3` and `emsr435_burned_7` are clipped at that edge. `emsr435_burned_1` had a self-intersecting ring and is repaired with GEOS `make_valid` (area preserved within 1%). Roads reuse the OSM importer rules (`_directions`, `_allowed`, `_node_passable`, class speeds capped by `maxspeed`) but split ways only at junctions, so an edge carries the full polyline between intersections. Barrier nodes without explicit access are impassable. Roads within 0.004° of the scenario edge are dropped so their exposure tube stays inside the forecast domain, and only the largest connected component is kept. Demonstration starts (Kopachi, Yaniv station, Novoshepelychi) are graph nodes with the required `synthetic` provenance; only the start location is a demonstration choice.

Assumptions, each also recorded in the scenario's source limitations or forecast limitations:

1. **Copernicus availability.** The activation page shows delivery `2020-04-23 18:53:07` without an offset. `available_at` and every observation's `received_at` are set to `2020-04-23T19:00:00Z`: the displayed value read as UTC (the latest plausible reading) rounded up to the next hour. The forecast reference time is the same instant.
2. **Wind timeliness and category.** ERA5 is a reanalysis published days later. It stands in for the operational analysis available at the cutoff. It is labelled `observed` (non-synthetic) because the public manifest has no reanalysis category. One 0.25° grid value is applied to the whole area and horizon.
3. **Spread rates.** `spread_rate_assumption` sets head 0.4, back 0.02 and flank 0.08 m/s. This is an order of magnitude from the CSIRO grassland model (Cheney et al. 1998, about 1.2 m/s for cured grass at 9 km/h, halved for spring moisture and partial curing) and Polesie pine-litter surface-fire rates, not a calibration for this fire. The forecast engine uses it only for non-synthetic scenarios without explicit `ForecastParameters` and reports `rate_basis: scenario_assumption`.
4. **Frame cells.** `frame_cell_size_m: 100` keeps the 20 × 22 km domain within the frame grid budget (the default is 60 m).
5. **Destinations.** The places are real but `unverified`. Historical scenarios may route to unverified destinations, and every such route result carries the warning "Historical replay: destinations are real places that are not officially verified as safe or open." Current and synthetic scenarios keep the previous eligibility rules.

Chornobyl town lies south of the Leliv checkpoint barrier, which the importer treats as impassable, so the checkpoint itself is the destination toward the town.

## Shared engine input

`app.scenarios.load_hazard_inputs(scenario_id, storage)` returns validated `HazardInputs` with bounds, metric CRS, forecast reference time, observations, wind, a directed road graph, optional terrain and land-cover files, and source metadata. Detection, Forecast, and Planner can consume their relevant inputs through typed Python interfaces. These models are independent of FastAPI and SQLite. The loader raises `FileNotFoundError` when the requested bundle is unavailable. [Engine responsibilities](ARCHITECTURE.md#backend-responsibilities)

The API loads the catalog at startup. It always lists the packaged `scenario_emsr435` replay (below). A privately prepared `prepared/emsr435/scenario.json` with the same scenario ID overrides the packaged one when it passes validation. Every required source needs verified availability by the reference time. Historical observations preserve their own acquisition and availability times and cannot use synthetic values. Keep a thermal anomaly, an active fire observation, and a burned area as separate observation types.
