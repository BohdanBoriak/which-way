import { ApiError } from './client'
import { validPosition } from './routeResult'
import type { Position } from './types'
import { id, nonempty, nonnegative, record, utcTimestamp } from './validation'

/** West, South, East, North in degrees. */
export type Bbox = readonly [number, number, number, number]

export type LiveFireHotspot = {
  coordinates: Position
  sourceId: string
  observedAt: string
  confidence: 'low' | 'nominal' | 'high'
  frpMw: number | null
}

export type LiveFireSource = { id: string; name: string; status: 'current' | 'stale' | 'failed'; updatedAt: string | null }

export type LiveFires = {
  status: 'available' | 'unavailable'
  reason: null | 'live_observations_disabled' | 'provider_unavailable' | 'observations_stale'
  attribution: string
  sources: LiveFireSource[]
  latestObservationAt: string | null
  count: number
  truncated: boolean
  hotspots: LiveFireHotspot[]
}

export const MAX_LIVE_FIRES = 3000
const confidences = ['low', 'nominal', 'high'] as const
const sourceStates = ['current', 'stale', 'failed'] as const
const integer = (value: unknown): value is number => nonnegative(value) && Number.isInteger(value)

function parseSource(value: unknown): LiveFireSource | undefined {
  const source = record(value)
  const status = sourceStates.find((state) => state === source?.status)
  if (!source || !id(source.source_id) || !nonempty(source.name) || !nonempty(source.dataset_reference) || !status
    || (source.updated_at !== null && !utcTimestamp(source.updated_at))) return
  return { id: source.source_id, name: source.name, status, updatedAt: source.updated_at as string | null }
}

function parseHotspot(value: unknown): LiveFireHotspot | undefined {
  const feature = record(value)
  const geometry = record(feature?.geometry)
  const properties = record(feature?.properties)
  const confidence = confidences.find((level) => level === properties?.confidence)
  if (!feature || feature.type !== 'Feature' || geometry?.type !== 'Point' || !validPosition(geometry.coordinates)
    || !properties || !id(properties.source_id) || !utcTimestamp(properties.observed_at) || !confidence
    || (properties.frp_mw !== null && !nonnegative(properties.frp_mw))) return
  return {
    coordinates: [geometry.coordinates[0], geometry.coordinates[1]], sourceId: properties.source_id,
    observedAt: properties.observed_at, confidence, frpMw: properties.frp_mw as number | null,
  }
}

function validReason(status: unknown, reason: unknown): reason is LiveFires['reason'] {
  if (status === 'available') return reason === null || reason === 'observations_stale'
  return status === 'unavailable' && (reason === 'provider_unavailable' || reason === 'live_observations_disabled')
}

/** Validate a listLiveFires response. Anything outside the contract is rejected rather than drawn. */
export function parseLiveFires(value: unknown): LiveFires {
  const invalid = () => new ApiError('The satellite fire layer could not be verified.', null, 'invalid_response')
  const result = record(value)
  const collection = record(result?.features)
  const features = collection?.features
  if (!result || !validReason(result.status, result.reason) || result.provider !== 'nasa_firms'
    || !nonempty(result.attribution) || !Array.isArray(result.sources)
    || (result.latest_observation_at !== null && !utcTimestamp(result.latest_observation_at))
    || !integer(result.max_observation_age_s) || result.max_observation_age_s < 1
    || !integer(result.count) || typeof result.truncated !== 'boolean'
    || collection?.type !== 'FeatureCollection' || !Array.isArray(features) || features.length > MAX_LIVE_FIRES
    || result.truncated !== features.length < result.count || features.length > result.count
    || (result.status === 'unavailable' && (features.length || result.count))) throw invalid()
  const sources: LiveFireSource[] = []
  for (const item of result.sources) {
    const source = parseSource(item)
    if (!source) throw invalid()
    sources.push(source)
  }
  const hotspots: LiveFireHotspot[] = []
  for (const item of features) {
    const hotspot = parseHotspot(item)
    if (!hotspot) throw invalid()
    hotspots.push(hotspot)
  }
  return {
    status: result.status as LiveFires['status'], reason: result.reason, attribution: result.attribution, sources,
    latestObservationAt: result.latest_observation_at as string | null, count: result.count,
    truncated: result.truncated, hotspots,
  }
}

/** The newest provider update among sources that still deliver data. */
export function layerUpdatedAt(layer: LiveFires): string | undefined {
  return layer.sources.filter((source) => source.status !== 'failed' && source.updatedAt)
    .map((source) => source.updatedAt as string).sort().at(-1)
}
