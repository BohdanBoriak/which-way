# Detection Engine

## Purpose and scope

WHICH WAY is an experimental decision-support prototype. Detection interprets prepared wildfire observations and supplies spatial evidence for model initialization. Satellite image processing, operational fire reconstruction, propagation, and evacuation analysis are separate tasks. The Python engine consumes the existing geodata models offline.

## Scientific foundations

- Copernicus EMS Rapid Mapping delivers information products derived from acquired and interpreted imagery. Delineation describes event impact and extent, and monitoring products update that assessment. Acquisition and product delivery are distinct events. The first usable image can have partial coverage or visibility limitations. [Rapid Mapping portfolio](https://mapping.emergency.copernicus.eu/about/rapid-mapping-portfolio/) · [Using Earth Observation Data](https://mapping.emergency.copernicus.eu/about/using-of-earth-observation-data/)
- GWIS reports that overpass timing, clouds, and weaker or smaller fires can leave fires undetected. NASA FIRMS documents both fire detections and other thermal signals in VIIRS products. Its point coordinates represent pixel centers. [GWIS Active Fire Detection](https://gwis.jrc.ec.europa.eu/about-gwis/technical-background/active-fire-detection) · [NASA FIRMS VIIRS Firehotspots](https://firms.modaps.eosdis.nasa.gov/content/descriptions/FIRMS_VIIRS_Firehotspots.html)
- EFFIS maps burned scars as an impact product. The EMSR435 Monit03 source map describes its burned-area delineation as cumulative across earlier products. The Monit03 archive separately labels active flame points. [EFFIS Rapid Damage Assessment](https://forest-fire.emergency.copernicus.eu/about-effis/technical-background/rapid-damage-assessment) · [EMSR435 Monit03 map](https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR435/EMSR435_AOI01_DEL_MONIT03_r1_RTP01_v1.pdf)

## Observation taxonomy and P0 policy

The geometry rules and seed eligibility are engineering policies for this prototype. Source classification and provenance retain their original meaning.

| Observation | Supported geometry | Interpretation |
| --- | --- | --- |
| active_fire | Point, Polygon, MultiPolygon | Evidence of active fire at acquisition. Current and historical scenarios can use it to initialize spread. A mapped flame point leaves the time and location of original ignition unresolved. |
| thermal_anomaly | Point | Unconfirmed heat evidence retained separately. P0 assigns no seeds, confidence scores, fire radiative power, temperature, or positional precision to this class. Future assimilation can use attributable, source-specific confidence and corroboration rules. |
| burned_area | Polygon, MultiPolygon | Evidence of prior impact. Keep it available for subsequent hazard and accessibility analysis. Current fire and road-access conditions need independent evidence. |
| synthetic_ignition | Point | A fictional seed for a synthetic scenario. Its explicitly selected record defines the initialization. |

## Mathematical formulation and temporal eligibility

Let T be the UTC forecast reference time, Aᵢ the acquisition time of observation i, and Rᵢ the time it became available. For every observation in the validated snapshot require `Aᵢ ≤ Rᵢ ≤ T`. The declared observation source also needs a verified availability time at or before Rᵢ. For observed sources it needs a documented availability record. The engine checks the supplied metadata, and verification of the evidence itself belongs to source preparation. Unknown availability, future input, or inconsistent timestamps cause a typed error. A direct engine call applies these checks as well.

All elapsed values are in seconds with fractional precision:

- Observation age is `T − Aᵢ`.
- Acquisition-to-availability latency is `Rᵢ − Aᵢ`.
- Availability-to-reference lag is `T − Rᵢ`.

P0 has no universal age threshold. In historical experiments an eligible acquisition can serve as an initial hypothesis at T. **WW-R11** tracks the unresolved development between acquisition and T. Future Forecast validation should carry the observation ages with the initialization and document how this uncertainty is evaluated. The coordinates alone provide no contemporaneous operational front.

## Spatial eligibility, coverage, and uncertainty

Observations are WGS84 `(longitude, latitude)` pairs. Shared geodata models enforce finite geographic coordinates, valid axis ranges, and closed polygon rings with distinct vertices. The engine verifies every vertex against both the scenario box and the declared source box, with inclusive boundaries. The boxes are interpreted as local, axis-aligned rectangles. Coordinates that are accidentally swapped yet remain inside both boxes require upstream validation to detect them.

Shapely 2.1.2 and its NumPy dependency are pinned in the backend constraints. Shapely uses GEOS to validate planar polygon topology, covering self-intersections, invalid holes, and invalid MultiPolygon component overlap. This predicate uses the geometry as supplied. The engine preserves its coordinates and ring order and performs no geographic distance, area, clipping, or buffering operation. The public GeoJSON serializer checks closure and topology, then normalizes winding on a serialized copy. Exterior rings are counterclockwise and holes are clockwise. The source and Detection result retain their original coordinates, and invalid topology fails validation. Metric raster and topology-to-grid decisions belong to the Forecast Engine. [Shapely validity predicate](https://shapely.readthedocs.io/en/2.1.2/reference/shapely.is_valid.html)

`DetectionResult.bounds` describes the computational scenario. `source_coverages` carries each observation source's declared box separately. The returned seed geometries mark the evidence used. The boxes provide neither a completeness mask nor evidence of fire absence inside them. The result carries each observation source's limitations prefixed with its source ID, plus the applicable P0 uncertainty statements. The existing publisher includes those statements in Manifest 1.0's limitations list. This partially addresses WW-R06. Meteorological source limitations and model coverage remain separate handoff work.

## Seed selection

1. Verify UTC, exact snapshot membership of the selected observation, unique IDs, source existence, compatible provenance, availability, and spatial validity. An invalid snapshot fails closed.
2. In current or historical scenarios with eligible selected `active_fire` observation j, use the set of eligible `active_fire` observations i for which `source(i) = source(j)` and `Aᵢ = Aⱼ`. The timestamp matches exactly. Different products or acquisitions stay separate. **WW-R12** tracks incident association for products that capture several separate fires in the same acquisition. Those scenarios need an explicit association between each seed and its incident.
3. In a synthetic scenario use the selected `synthetic_ignition` alone. New snapshots exclude other catalog ignitions and preserve sources still used by weather and roads. Publication applies the same rule to previously stored snapshots. The catalog retains its original observations. This addresses WW-R08.
4. A selected burned polygon or unconfirmed hotspot fails with `insufficient_spread_seeds`. P0 has no corroboration or substitution rule for such a selection.
5. Return the original seed geometries ordered by observation ID. Return burned observations and thermal anomalies separately in the same deterministic ID order.

For P0, `initial_hazard` and `spread_seeds` refer to the same geometries. The former denotes evidence for the initial model state. The latter tells the downstream solver where it can initialize spread under the chosen experiment. Points retain zero area and polygons retain their full part and ring structure.

## Input and output contracts

`detect(HazardInputs, Observation, datetime) -> DetectionResult` conforms to the existing protocol. It accepts typed models and leaves input objects intact. The result preserves the original fields and adds ordered seed observation IDs, typed observation timings, unconfirmed thermal observations, and typed source coverage. `source_ids` identifies the seed source. Timings and source coverage describe the validated observations supplied to Detection, including observations from other acquisitions.

`DetectionError` subclasses carry stable codes for insufficient seeds, invalid initial selection, unverified availability, inconsistent coverage, invalid geometry, incompatible provenance, invalid reference time, and invalid inputs. The orchestrator persists the code with the corresponding fixed public message in the existing `error.code` and `error.message` fields. The standard WW-02.2 composition registers Detection and Forecast, and jobs return `engine_unavailable` while Planner remains unavailable. [Forecast Engine](FORECAST_ENGINE.md)

## Computational complexity

For N observations, S source records and V coordinate vertices, indexing, ordering, spatial containment and the remaining Python work cost `O(S + N log N + V)` time and `O(S + N + V)` space, including the returned geometry copies. GEOS topology validation runs per polygonal observation and adds a data-dependent cost.

## Verification methodology and results

Cases D01–D24 use analytically specified, offline expectations. They compare exact geometry, membership and timing values, and permute observation and source order. Direct-call cases use deliberately invalid model copies to verify that bypassing scenario preparation cannot yield successful Detection. Pipeline cases run real Detection with test-only Forecast and Planner and inspect the published observations. They cover new and previously stored snapshots and the standard runtime without those two engines.

| Group | Result |
| --- | --- |
| Interpretation, validation, and reproducibility | 36 direct test cases passed. |
| Snapshot and Pipeline integration | 4 cases passed. |
| Publication and error propagation (WW-02.1-R1) | 5 regressions passed, covering winding, invalid topology, and safe error persistence. |
| Full backend on Linux | 142 passed, including all 137 WW-02.1 cases and the 5 R1 regressions. |
| Full backend on Windows (WW-02.1 baseline) | 136 passed. The symbolic-link case was skipped because the host lacked the required privilege. |
| Contracts, packaging and deployment | Canonical contract checks, generated OpenAPI validation, wheel build, dependency checks and Compose configuration passed. Both containers started. Nginx served all seven live API operations and denied access to staging and private files. |

### EMSR435 historical candidate

To reproduce the read-only check, use `private_storage()` and locate `raw/emsr435/monit03.zip`, its `.download.json` record, and `prepared/emsr435/{candidate,observations}.json`. Verify the raw bytes against `VECTOR_SIZE` and `VECTOR_SHA256` from `app.geodata.copernicus`. Re-parse with `read_fire_data` and compare the results with the prepared files and the archive feature labels and geometries. Call `validate_observation_geometry` for each record using the candidate bounds and its source coverage. This spatial check requires no assumed availability time or wind.

- **Parsing verified.** Local Monit03 ZIP size and SHA-256 matched the pinned source. Re-parsing reproduced the prepared observations and candidate source metadata.
- **Scientific observation interpretation verified.** Eight active-flame points from one acquisition group match the product's active-flame records and pass the spatial checks. Seven distinct accumulated burned-area features retain their original geometries. Six pass the spatial checks. GEOS rejects `emsr435_burned_1` for a ring self-intersection. The verification read the archive and prepared files without writing to them.
- **Historical forecast readiness unverified.** The Monit03 map gives SPOT7 acquisition at `2020-04-23T09:04:00Z`. The activation page displays delivery as `2020-04-23 18:53:07` without an explicit offset. UTC product availability and cutoff-eligible wind remain unconfirmed. The candidate also needs an explicit upstream disposition for the invalid ring. It remains outside the live catalog. [EMSR435 activation](https://mapping.emergency.copernicus.eu/activations/EMSR435/) · [Monit03 source map](https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR435/EMSR435_AOI01_DEL_MONIT03_r1_RTP01_v1.pdf)

## Known limitations and Forecast Engine handoff

P0 supplies initialization geometries and data lineage. It leaves the active perimeter, pre-reference evolution, and unseen areas unresolved. It evaluates source boxes for containment, and an explicit observation footprint or coverage mask requires further data. A source-specific age policy or confidence-assimilation method needs independent evidence and validation.

The Forecast Engine should transform these geometries to the declared metric CRS and document reproducible cell initialization, particularly for unbuffered points and polygon holes. It should retain the observation clock and provenance, report modeled coverage separately from scenario and source bounds, and keep burned areas independent of spread seeds and road-access assumptions. The arrival field should preserve the distinction between finite arrival, no arrival within the evaluated horizon, and insufficient data.

## Verified references

Primary product references were checked directly. [Copernicus EMS Rapid Mapping portfolio](https://mapping.emergency.copernicus.eu/about/rapid-mapping-portfolio/) · [Copernicus EMS Using Earth Observation Data](https://mapping.emergency.copernicus.eu/about/using-of-earth-observation-data/) · [GWIS Active Fire Detection](https://gwis.jrc.ec.europa.eu/about-gwis/technical-background/active-fire-detection) · [NASA FIRMS VIIRS Firehotspots](https://firms.modaps.eosdis.nasa.gov/content/descriptions/FIRMS_VIIRS_Firehotspots.html) · [EFFIS Rapid Damage Assessment](https://forest-fire.emergency.copernicus.eu/about-effis/technical-background/rapid-damage-assessment) · [EMSR435 activation](https://mapping.emergency.copernicus.eu/activations/EMSR435/) · [EMSR435 Monit03 source map](https://cems-mapping-website.s3.eu-west-1.amazonaws.com/static/activations/EMSR435/EMSR435_AOI01_DEL_MONIT03_r1_RTP01_v1.pdf)
