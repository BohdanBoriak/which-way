import { ApiError, apiPost } from '../api/client'
import { api } from '../api/operations'
import { validPosition } from '../api/routeResult'
import type { Position } from '../api/types'
import { id, nonempty, nonnegative, record, utcTimestamp } from '../api/validation'

export type LiveGuidance = {
  status: 'ready' | 'pending' | 'no_live_hotspot' | 'unavailable'
  reason: string | null
  incidentId: string | null
  forecastId: string | null
  hotspot: { coordinates: Position; observedAt: string } | null
  distanceM: number | null
  limitations: string[]
}

const statuses = ['ready', 'pending', 'no_live_hotspot', 'unavailable'] as const

/** Validate a requestLiveGuidance response; ready and pending require incident and forecast ids. */
export function parseLiveGuidance(value: unknown): LiveGuidance | undefined {
  const result = record(value)
  const status = statuses.find((item) => item === result?.status)
  if (!result || !status || (result.reason !== null && !nonempty(result.reason))
    || !Array.isArray(result.limitations) || !result.limitations.every(nonempty)
    || (result.distance_m !== null && !nonnegative(result.distance_m))) return
  const ready = status === 'ready' || status === 'pending'
  if (ready && !(id(result.incident_id) && id(result.forecast_id))) return
  const spot = record(result.hotspot)
  const position = record(spot?.position)
  const hotspot = spot && position?.type === 'Point' && validPosition(position.coordinates) && utcTimestamp(spot.observed_at)
    ? { coordinates: position.coordinates, observedAt: spot.observed_at } : null
  if (result.hotspot !== null && !hotspot) return
  return {
    status, reason: result.reason as string | null,
    incidentId: ready ? result.incident_id as string : null, forecastId: ready ? result.forecast_id as string : null,
    hotspot, distanceM: result.distance_m as number | null, limitations: result.limitations as string[],
  }
}

export async function requestLiveGuidance(position: Position, signal?: AbortSignal): Promise<LiveGuidance> {
  const value = await apiPost<unknown>('/api/live-guidance', { position: { type: 'Point', coordinates: position } }, signal)
  const parsed = parseLiveGuidance(value)
  if (!parsed) throw new ApiError('The live forecast response could not be verified.', null, 'invalid_response')
  return parsed
}

/** Poll a pending forecast until it completes, fails or the time limit passes. */
export async function waitForForecast(forecastId: string, signal: AbortSignal, limitMs = 90_000): Promise<'completed' | 'failed' | 'pending'> {
  const deadline = Date.now() + limitMs
  while (!signal.aborted && Date.now() < deadline) {
    const status = await api.forecast(forecastId, signal)
    if (status?.status === 'completed' || status?.status === 'failed') return status.status
    await new Promise((resolve) => window.setTimeout(resolve, 2000))
  }
  return 'pending'
}
