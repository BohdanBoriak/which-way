import Ajv2020, { type ValidateFunction } from 'ajv/dist/2020.js'
import addFormats from 'ajv-formats'
import type { Feature, FeatureCollection, LineString, MultiPolygon, Point, Polygon } from 'geojson'
import geoSchema from './schemas/geojson.schema.json?raw'
import manifestSchema from './schemas/forecast-manifest.schema.json?raw'
import previewManifestSchema from './schemas/forecast-manifest-1.1.schema.json?raw'
import evacuationSchema from './schemas/evacuation-layers.schema.json?raw'
import { ApiError, artifactGet } from '../api/client'
import { api } from '../api/operations'
import type { Bounds, Destination, DestinationProperties, Observation, Provenance, ScenarioType, Source } from '../api/types'

type Properties = { provenance: Provenance; forecast_id?: string }
type HazardProperties = { forecast_id: string; offset_s: number; valid_at: string; provenance: 'modeled' | 'synthetic' }
export type RoadStatus = 'already_affected' | 'predicted_affected' | 'not_affected_within_horizon' | 'unknown'
export type RoadProperties = {
  edge_id: string
  forecast_id: string
  availability_status: RoadStatus
  seconds_to_hazard: number | null
  hazard_arrival_time: string | null
  provenance: 'modeled' | 'synthetic'
}
export type ObservationType = 'thermal_anomaly' | 'active_fire' | 'burned_area' | 'synthetic_ignition'
type ObservationProperties = Observation & { observation_type: ObservationType; provenance: 'observed' | 'synthetic' }
export type DeadlineProperties = {
  forecast_id: string
  node_id: string
  provenance: 'modeled' | 'synthetic'
} & ({ status: 'deadline_known'; latest_departure_time: string }
  | { status: 'no_route' | 'insufficient_data'; latest_departure_time: null })
type Collection<Role, G extends Point | LineString | Polygon | MultiPolygon, P> =
  FeatureCollection<G, P> & { role: Role; forecast_id: string }
export type ForecastLayer =
  | Collection<'observations', Point | Polygon | MultiPolygon, ObservationProperties>
  | Collection<'hazard_forecast', Polygon | MultiPolygon, HazardProperties>
  | Collection<'road_clock', LineString, RoadProperties>
  | Collection<'evacuation_points', Point, DestinationProperties>
  | Collection<'evacuation_deadlines', Point, DeadlineProperties>
export type LayerRole = ForecastLayer['role']
export type Manifest = {
  schema_version: '1.0' | '1.1'
  forecast_id: string
  incident_id: string
  scenario_id: string
  scenario_type: ScenarioType
  hazard_type: 'wildfire'
  created_at: string
  forecast_reference_time: string
  forecast_horizon_s: number
  forecast_step_s: number
  bounds: Bounds
  model: { name: string; version: string } | null
  sources: Array<Source & Pick<Observation, 'observed_at' | 'received_at'>>
  limitations: string[]
  layers: { id: string; title: string; role: LayerRole | 'critical_roads'; url: string; provenance: Provenance[]; source_ids: string[] }[]
  analytics?: { url: string }
}
export type ForecastData = { manifest: Manifest; layers: ForecastLayer[] }

const ajv = new Ajv2020({ strict: false })
addFormats(ajv, ['date-time'])
// Register the packaged canonical schemas under one base URI so relative references resolve in the Docker build too.
const schemaBase = 'https://which-way.local/contracts/'
ajv.addSchema(JSON.parse(geoSchema), schemaBase + 'geojson.schema.json')
ajv.addSchema(JSON.parse(manifestSchema), schemaBase + 'forecast-manifest.schema.json')
ajv.addSchema(JSON.parse(previewManifestSchema), schemaBase + 'forecast-manifest-1.1.schema.json')
ajv.addSchema(JSON.parse(evacuationSchema), schemaBase + 'evacuation-layers.schema.json')
const validateBaseLayer = ajv.getSchema(schemaBase + 'geojson.schema.json') as ValidateFunction<ForecastLayer>
const validateDeadlineLayer = ajv.getSchema(schemaBase + 'evacuation-layers.schema.json#/$defs/EvacuationDeadlines') as ValidateFunction<ForecastLayer>
const validateManifest10 = ajv.getSchema(schemaBase + 'forecast-manifest.schema.json') as ValidateFunction<Manifest>
const validateManifest11 = ajv.getSchema(schemaBase + 'forecast-manifest-1.1.schema.json') as ValidateFunction<Manifest>

function isManifest(value: unknown): value is Manifest {
  return value && typeof value === 'object' && 'schema_version' in value && value.schema_version === '1.1'
    ? validateManifest11(value) : validateManifest10(value)
}

function isLayer(value: unknown, role: Manifest['layers'][number]['role']): value is ForecastLayer {
  if (role === 'evacuation_deadlines') return validateDeadlineLayer(value)
  return validateBaseLayer(value) && value.role === role
}

function invalid(message: string): never {
  throw new ApiError(`Forecast unavailable: ${message}`)
}

type ForecastIdentity = { forecast_id: string; incident_id: string; scenario_id: string }

export async function confirmPublishedForecast(
  expected: ForecastIdentity,
  signal?: AbortSignal,
) {
  const forecast = await api.forecast(expected.forecast_id, signal)
  const directory = `/data/forecasts/${expected.forecast_id}/`
  if (forecast?.forecast_id !== expected.forecast_id || forecast.incident_id !== expected.incident_id) {
    invalid('forecast status does not match the incident and forecast')
  }
  if (forecast.status !== 'completed') invalid('the forecast is not published')
  if (forecast.manifest_url !== `${directory}manifest.json`) invalid('manifest URL does not match the forecast')
  return { directory, manifestUrl: forecast.manifest_url }
}

export async function loadForecastData(expected: ForecastIdentity, signal?: AbortSignal): Promise<ForecastData> {
  const { directory, manifestUrl } = await confirmPublishedForecast(expected, signal)
  const manifest = await artifactGet(manifestUrl, signal)
  if (!isManifest(manifest)) invalid('invalid manifest')
  if (manifest.forecast_id !== expected.forecast_id || manifest.incident_id !== expected.incident_id
    || manifest.scenario_id !== expected.scenario_id) invalid('manifest identifiers do not match')
  const reference = Date.parse(manifest.forecast_reference_time)
  const step = manifest.forecast_step_s
  const horizon = manifest.forecast_horizon_s
  const [west, south, east, north] = manifest.bounds
  if (!Number.isFinite(reference) || horizon % step || west >= east || south >= north) invalid('invalid forecast bounds or timeline')
  if (new Set(manifest.layers.map((layer) => layer.role)).size !== manifest.layers.length
    || new Set(manifest.layers.map((layer) => layer.id)).size !== manifest.layers.length
    || new Set(manifest.layers.map((layer) => layer.url)).size !== manifest.layers.length) invalid('duplicate layers')

  const sources = new Map(manifest.sources.map((source) => [source.source_id, source]))
  if (sources.size !== manifest.sources.length) invalid('duplicate sources')
  for (const entry of manifest.layers) {
    if (!entry.url.startsWith(directory)) invalid(`layer ${entry.role} points to a different forecast`)
    if (entry.source_ids.some((id) => !sources.has(id))) invalid(`unknown source in ${entry.role} layer`)
  }
  if (manifest.analytics && manifest.analytics.url !== directory + 'evacuation-analytics.json') {
    invalid('analytics points to a different forecast')
  }
  const supported = manifest.layers.filter(({ role }) => role !== 'critical_roads')
  const layers = await Promise.all(supported.map(async (entry) => {
    const layer = await artifactGet(entry.url, signal)
    if (!isLayer(layer, entry.role) || layer.forecast_id !== expected.forecast_id) {
      invalid(`invalid or mismatched ${entry.role} layer`)
    }
    const features: Feature<GeoJSON.Geometry, Properties>[] = layer.features
    for (const { properties } of features) {
      if (properties.forecast_id !== undefined && properties.forecast_id !== expected.forecast_id) {
        invalid(`feature in ${entry.role} belongs to another forecast`)
      }
      if (!entry.provenance.includes(properties.provenance)) invalid(`inconsistent ${entry.role} provenance`)
    }
    if (layer.role === 'observations' && layer.features.some(({ properties }) =>
      !entry.source_ids.includes(properties.source_id) || sources.get(properties.source_id)?.provenance !== properties.provenance)) {
      invalid('an observation does not match its declared source')
    }
    if (layer.role === 'hazard_forecast' && layer.features.some(({ properties }) => {
      const offset = properties.offset_s
      return offset > horizon || offset % step !== 0 || Date.parse(properties.valid_at) !== reference + offset * 1000
    })) invalid('hazard forecast contains an invalid frame')
    if (layer.role === 'road_clock' && layer.features.some(({ properties }) => {
      const arrival = properties.hazard_arrival_time === null ? null : Date.parse(properties.hazard_arrival_time)
      if (properties.availability_status === 'already_affected') return arrival !== null && arrival > reference
      if (properties.availability_status !== 'predicted_affected') return false
      const offset = properties.seconds_to_hazard!
      return offset > horizon || arrival !== reference + offset * 1000
    })) invalid('Road Clock contains an invalid arrival time')
    if (layer.role === 'evacuation_deadlines') {
      const referenceSecond = Math.floor(reference / 1000)
      const firstSecond = referenceSecond + Number(/\.\d*[1-9]\d*Z$/.test(manifest.forecast_reference_time))
      const lastSecond = referenceSecond + horizon
      const nodes = new Set<string>()
      for (const { properties } of layer.features) {
        if (nodes.has(properties.node_id)) invalid('duplicate evacuation deadline node')
        nodes.add(properties.node_id)
        if (properties.status === 'deadline_known') {
          const second = Date.parse(properties.latest_departure_time) / 1000
          if (!Number.isInteger(second) || second < firstSecond || second > lastSecond) {
            invalid('evacuation deadline falls outside the forecast horizon')
          }
        }
      }
    }
    return layer
  }))
  return { manifest, layers }
}

export function forecastDestinations(data: ForecastData | undefined): Destination[] {
  const layer = data?.layers.find((layer) => layer.role === 'evacuation_points')
  return layer?.features.map(({ geometry, properties }) => ({
    ...properties, position: { type: geometry.type, coordinates: [geometry.coordinates[0]!, geometry.coordinates[1]!] },
  })) ?? []
}
