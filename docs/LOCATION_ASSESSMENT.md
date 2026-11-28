# Location assessment

`POST /api/location/assessment` tells a resident whether the prototype knows of a modeled hazard or recent satellite thermal anomalies near one position. It is experimental decision support, not an alerting or evacuation safety system. The contract is in [openapi.yaml](../contracts/openapi.yaml) (`assessLocation`), with synthetic examples in [api.json](../contracts/examples/api.json). Implementation: `backend/app/location.py`, `backend/app/live_fires.py`, `assess_location` in `backend/app/main.py`.

## Data sources

- **Forecasts.** Published hazard forecasts of active incidents whose scenario is `current`. Synthetic and historical scenarios never produce `active_hazard`.
- **NASA FIRMS near-real-time VIIRS active fire files**, keyless public 24-hour regional CSV files for `Europe` and `Russia_Asia`, from NOAA-20 (`J1_VIIRS_C2`) and NOAA-21 (`J2_VIIRS_C2`). Each satellite is a separate source. S-NPP is excluded: its public file had not been updated since 2026-11-12 when checked on 2026-11-28. No API key is needed.
- **EFFIS was evaluated and not used for live hotspots.** Its WMS/WFS services are public under CC BY 4.0, but they offer no public active-hotspot layer, only burnt areas.

Official documentation: [FIRMS active fire data](https://firms.modaps.eosdis.nasa.gov/active_fire/), [FIRMS FAQ](https://www.earthdata.nasa.gov/data/tools/firms/faq), [FIRMS Area API](https://firms.modaps.eosdis.nasa.gov/api/area/), [EFFIS data license](https://forest-fire.emergency.copernicus.eu/about-effis/data-license). Responses carry the FIRMS acknowledgement in `observation_data.attribution`.

## Privacy

The backend downloads whole regional files, so FIRMS never receives a user position. Positions are used in memory for one request and are neither stored nor logged. Responses use `Cache-Control: no-store`.

## Freshness and coverage

- Regional files are fetched in parallel with a 10 s timeout and a 16 MiB limit, and cached in memory for 10 minutes (60 s after a total failure).
- A source is `current` only when both regional files were retrieved and the oldest `Last-Modified` time is at most 3 hours old. Otherwise it is `stale` or `failed`. Only `current` sources contribute observations.
- Observations count when acquired within the last 24 hours and lie within the effective search radius: the configured radius plus the position accuracy, counting at most 5000 m of accuracy. At most 10 observations are returned, nearest first; `observation_count` gives the total.
- A geolocation fix needs an accuracy of at most 5000 m and must be at most 15 minutes old. Manual positions skip both checks. A position time more than 5 minutes in the future is rejected with 422.

## Status decision order

1. `active_hazard` when the position uncertainty area intersects a hazard frame of a completed, unexpired forecast of an active current incident. Sets `incident_id`, `forecast_id` and `first_hazard_at`.
2. Outside the service bounds: `insufficient_coverage` / `outside_coverage`. FIRMS is not queried.
3. `nearby_observations` when any current thermal anomaly is within the effective radius, even if the fix is uncertain or stale.
4. `insufficient_coverage` with `position_too_uncertain` or `position_stale`.
5. `unavailable` / `live_observations_disabled` when live observations are turned off.
6. `no_known_hazards` when at least one source is current and nothing was found.
7. `insufficient_coverage` / `observations_stale` when no source is current but one is stale.
8. `unavailable` / `provider_unavailable` when every source failed.

Any technical failure yields `unavailable` / `assessment_failed`. Missing evidence never becomes `no_known_hazards`.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `WHICH_WAY_LIVE_FIRES` | `1` | `0` turns off FIRMS retrieval. |
| `WHICH_WAY_LOCATION_SEARCH_RADIUS_M` | `20000` | Observation search radius in meters, 1000 to 100000. |

## Limitations

- Service bounds are a conservative box `[-25, 34, 45, 72]` (west, south, east, north) inside the two FIRMS regions.
- FIRMS `acq_date` and `acq_time` are taken as UTC, as stated in the FIRMS attribute documentation.
- Near-real-time data arrive about 3 hours after the overpass. Clouds, smoke, overpass timing and small or short-lived fires can prevent detection.
- A thermal anomaly is not a confirmed wildfire. The search radius is not a hazard zone or a safe distance.
- The position uncertainty area used for forecast matching approximates a metric circle by a degree-space ellipse with a local scale.
- No current-scenario incidents exist yet, so the `active_hazard` path is dormant in production.
- Not implemented: the FIRMS Area API with a MAP_KEY (a possible `WHICH_WAY_FIRMS_MAP_KEY`), which would allow smaller requests but would send a bounding box to the provider. Keys are issued at <https://firms.modaps.eosdis.nasa.gov/api/map_key/>.
