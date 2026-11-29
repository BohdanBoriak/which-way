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
