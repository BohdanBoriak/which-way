import { ApiError, apiPost } from './client'
import type { Position, ScenarioDetail } from './types'
import type { LiveFireHotspot } from './liveFires'

/** Build a current scenario on the server from the live FIRMS detection nearest to the position (operator command). */
export async function createLiveScenario(position: Position, signal?: AbortSignal): Promise<ScenarioDetail> {
  const result = await apiPost<ScenarioDetail>('/api/live-scenarios', { position: { type: 'Point', coordinates: position } }, signal)
  if (!result || typeof result.scenario_id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(result.scenario_id)
    || result.scenario_type !== 'current') {
    throw new ApiError('The live scenario could not be verified.', null, 'invalid_response')
  }
  return result
}

export type HotspotGroup = {
  position: Position
  count: number
  latest: string
  maxFrpMw: number | null
}

/** Group nominal and high confidence hotspots into ~0.1 degree cells, largest and newest first. */
export function groupHotspots(hotspots: LiveFireHotspot[], limit = 8): HotspotGroup[] {
  const cells = new Map<string, { items: LiveFireHotspot[] }>()
  for (const item of hotspots) {
    if (item.confidence === 'low') continue
    const key = `${Math.round(item.coordinates[0] * 10)}:${Math.round(item.coordinates[1] * 10)}`
    const cell = cells.get(key) ?? { items: [] }
    cell.items.push(item)
    cells.set(key, cell)
  }
  return [...cells.values()].map(({ items }) => {
    const newest = items.reduce((a, b) => (b.observedAt > a.observedAt ? b : a))
    const frp = items.map((item) => item.frpMw).filter((value): value is number => value !== null)
    return { position: newest.coordinates, count: items.length, latest: newest.observedAt, maxFrpMw: frp.length ? Math.max(...frp) : null }
  }).sort((a, b) => b.count - a.count || b.latest.localeCompare(a.latest)).slice(0, limit)
}

const liveScenarioMessages: Record<string, string> = {
  road_data_unavailable: 'Road data (OpenStreetMap) is temporarily unavailable. Try again in a minute.',
  weather_data_unavailable: 'Weather data (Open-Meteo) is temporarily unavailable. Try again in a minute.',
  live_fires_unavailable: 'Live satellite detections (NASA FIRMS) are unavailable right now. Try again later.',
  no_live_hotspot: 'This detection is no longer in the live satellite data. Search for detections again.',
  live_area_too_large: 'The area around this detection is too large for one forecast. Choose a smaller detection group.',
  no_live_road_network: 'OpenStreetMap has no drivable road network around this detection. A forecast area cannot be built here.',
  no_live_destinations: 'No suitable destinations were found in OpenStreetMap around this detection. A forecast area cannot be built here.',
  live_scenario_limit: 'The server limit for live forecast areas is reached. Try again later or reuse an existing area.',
  invalid_live_inputs: 'The live data for this area did not pass validation. Try again later or choose another detection.',
  network_unavailable: 'The server cannot be reached. Check the connection and try again.',
  invalid_response: 'The server response could not be verified. Try again.',
}

/** Operator-facing message for a failed live scenario build, specific to the backend error code where one is known. */
export function liveScenarioErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code && Object.hasOwn(liveScenarioMessages, error.code)) {
    return liveScenarioMessages[error.code]!
  }
  return error instanceof ApiError ? error.message : 'The forecast area could not be built. Try again.'
}
