import { api } from '../api/operations'
import { validPosition } from '../api/routeResult'
import type { Position } from '../api/types'
import { id, nonempty, nonnegative, record, utcTimestamp } from '../api/validation'
import type { LocationSelection } from './browserLocation'

export type ThermalObservation = {
  id: string
  coordinates: Position
  observedAt: string
  distanceM: number
  confidence: 'low' | 'nominal' | 'high'
  source: string
}

const coverageReasons = ['position_too_uncertain', 'position_stale', 'outside_coverage', 'observations_stale', 'coverage_unverified'] as const
type CoverageReason = typeof coverageReasons[number]
const unavailableReasons = ['provider_unavailable', 'live_observations_disabled', 'assessment_failed']

export type LocationAssessment =
  | { status: 'active_hazard'; incidentId: string; firstHazardAt: string }
  | { status: 'nearby_observations'; count: number; radiusM: number; observations: ThermalObservation[]; attribution: string }
  | { status: 'insufficient_coverage'; reason: CoverageReason }
  | { status: 'unavailable'; reason?: string }

function parseSource(value: unknown) {
  const source = record(value)
  if (!source || !id(source.source_id) || !nonempty(source.name) || !nonempty(source.dataset_reference)
    || (source.status !== 'current' && source.status !== 'stale' && source.status !== 'failed')
    || (source.updated_at !== null && !utcTimestamp(source.updated_at))) return
  return { id: source.source_id, name: source.name }
}

function parseObservationData(value: unknown) {
  const data = record(value)
  if (!data || data.provider !== 'nasa_firms' || !nonempty(data.attribution)
    || !nonnegative(data.max_observation_age_s) || !Number.isInteger(data.max_observation_age_s)
    || data.max_observation_age_s < 1 || (data.latest_observation_at !== null && !utcTimestamp(data.latest_observation_at))
    || !Array.isArray(data.sources)) return
  const sources = new Map<string, string>()
  for (const item of data.sources) {
    const source = parseSource(item)
    if (!source) return
    sources.set(source.id, source.name)
  }
  return { attribution: data.attribution, sources }
}

function parseObservation(value: unknown, sources?: ReadonlyMap<string, string>): ThermalObservation | undefined {
  const item = record(value)
  const position = record(item?.position)
  if (!item || !id(item.observation_id) || !id(item.source_id)
    || item.observation_type !== 'thermal_anomaly' || item.provenance !== 'observed'
    || position?.type !== 'Point' || !validPosition(position.coordinates)
    || !utcTimestamp(item.observed_at) || !nonnegative(item.distance_m)
    || (item.confidence !== 'low' && item.confidence !== 'nominal' && item.confidence !== 'high')
    || (item.frp_mw !== null && !nonnegative(item.frp_mw))) return
  return {
    id: item.observation_id, coordinates: position.coordinates, observedAt: item.observed_at,
    distanceM: item.distance_m, confidence: item.confidence, source: sources?.get(item.source_id) ?? item.source_id,
  }
}

function parseAssessment(value: unknown, source: LocationSelection['source']): LocationAssessment | undefined {
  const result = record(value)
  if (!result || !utcTimestamp(result.assessed_at) || result.position_source !== source
    || !nonnegative(result.search_radius_m) || result.search_radius_m === 0
    || !nonnegative(result.effective_search_radius_m) || result.effective_search_radius_m === 0
    || !nonnegative(result.observation_count) || !Number.isInteger(result.observation_count)
    || !Array.isArray(result.observations) || result.observations.length > Math.min(10, result.observation_count)
    || !Array.isArray(result.limitations) || !result.limitations.length || !result.limitations.every(nonempty)) return

  const data = parseObservationData(result.observation_data)
  if (result.observation_data !== null && !data) return
  const observations: ThermalObservation[] = []
  for (const item of result.observations) {
    const observation = parseObservation(item, data?.sources)
    if (!observation) return
    observations.push(observation)
  }

  const { status, reason, incident_id, forecast_id, first_hazard_at, observation_count: count } = result
  if (status === 'active_hazard') {
    if (reason === null && id(incident_id) && id(forecast_id) && utcTimestamp(first_hazard_at)) {
      return { status, incidentId: incident_id, firstHazardAt: first_hazard_at }
    }
    return
  }
  if (incident_id !== null || forecast_id !== null || first_hazard_at !== null) return
  if (status === 'nearby_observations' && reason === null && data && observations.length) {
    return { status, count, radiusM: result.effective_search_radius_m, observations, attribution: data.attribution }
  }
  if (status === 'no_known_hazards' && reason === null && data && count === 0) {
    // Older FIRMS servers exposed this status without confirmed spatial coverage.
    return { status: 'insufficient_coverage', reason: 'coverage_unverified' }
  }
  if (status === 'insufficient_coverage') {
    const knownReason = coverageReasons.find((candidate) => candidate === reason)
    if (knownReason && (knownReason !== 'coverage_unverified' || (data && count === 0))) {
      return { status, reason: knownReason }
    }
  }
  if (status === 'unavailable' && typeof reason === 'string' && unavailableReasons.includes(reason)) return { status, reason }
}

export async function assessLocation(location: LocationSelection, signal: AbortSignal): Promise<LocationAssessment> {
  signal.throwIfAborted()
  try {
    const result = await api.assessLocation({
      position: { type: 'Point', coordinates: location.coordinates },
      source: location.source,
      accuracy_m: location.accuracy ?? null,
      observed_at: new Date(location.timestamp).toISOString(),
    }, AbortSignal.any([signal, AbortSignal.timeout(35_000)]))
    signal.throwIfAborted()
    return parseAssessment(result, location.source) ?? { status: 'unavailable' }
  } catch {
    signal.throwIfAborted()
  }
  return { status: 'unavailable' }
}
