import { watch, type Ref } from 'vue'
import { useRouter, type LocationQuery } from 'vue-router'
import { validPosition } from '../api/routeResult'
import type { Position } from '../api/types'

/** Parse a legacy lon/lat start from an old link. New links never carry coordinates. */
export function queryPosition(query: LocationQuery): [number, number] | undefined {
  const lon = typeof query.lon === 'string' ? Number(query.lon) : NaN
  const lat = typeof query.lat === 'string' ? Number(query.lat) : NaN
  const position: [number, number] = [lon, lat]
  return Number.isFinite(lon) && Number.isFinite(lat) && validPosition(position) ? position : undefined
}

// The chosen start travels from the home screen to the route view in tab-scoped transient state, never in the URL.
// It is read once and deleted; an unused entry expires so it cannot surface later.
const PREFIX = 'ww.pending-start.'
export const PENDING_START_TTL_MS = 10 * 60_000
// Fallback when sessionStorage is blocked (private mode, sandboxed frame): this page only.
const memory = new Map<string, string>()

function session(): Storage | undefined {
  try {
    return typeof sessionStorage === 'undefined' ? undefined : sessionStorage
  } catch {
    return undefined
  }
}

export function savePendingStart(incidentId: string, position: Position, now = Date.now()) {
  const key = PREFIX + incidentId
  const value = JSON.stringify({ position: [position[0], position[1]], savedAt: now })
  try {
    const store = session()
    if (!store) throw new Error('unavailable')
    store.setItem(key, value)
  } catch {
    memory.set(key, value)
  }
}

/** Return the pending start for this incident once; the entry is removed whether or not it is valid. */
export function takePendingStart(incidentId: string, now = Date.now()): [number, number] | undefined {
  const key = PREFIX + incidentId
  let raw: string | null = null
  try {
    const store = session()
    raw = store?.getItem(key) ?? null
    store?.removeItem(key)
  } catch {
    // Unreadable storage: fall through to the in-memory entry.
  }
  raw ??= memory.get(key) ?? null
  memory.delete(key)
  if (!raw) return undefined
  try {
    const { position, savedAt } = JSON.parse(raw) as { position?: unknown; savedAt?: unknown }
    if (typeof savedAt !== 'number' || now < savedAt || now - savedAt > PENDING_START_TTL_MS) return undefined
    return Array.isArray(position) && validPosition(position) ? [position[0] as number, position[1] as number] : undefined
  } catch {
    return undefined
  }
}

/**
 * Use the start chosen on the home screen as the manual start of a current (live) scenario and calculate the route
 * once the forecast is verified. It runs once per incident and never applies to synthetic or historical scenarios.
 * A legacy link with lon/lat is applied once as well, and the coordinates are removed from the address bar at once.
 */
export function useQueryStart(options: {
  query: () => LocationQuery
  incidentId: Ref<string>
  currentScenario: Ref<boolean>
  forecastReady: () => boolean
  confirmManual: (longitude: number, latitude: number) => void
  calculate: () => unknown
}) {
  const router = useRouter() as ReturnType<typeof useRouter> | undefined
  let pending: { incident: string; position: [number, number] } | undefined
  let applied = ''
  watch(options.incidentId, (incident) => {
    if (!incident) return
    const query = options.query()
    const legacy = queryPosition(query)
    if ('lon' in query || 'lat' in query) {
      const rest = { ...query }
      delete rest.lon
      delete rest.lat
      void router?.replace({ query: rest })
    }
    const position = takePendingStart(incident) ?? legacy
    if (position) pending = { incident, position }
  }, { immediate: true })
  watch([options.incidentId, options.currentScenario, options.forecastReady], ([incident, current, ready]) => {
    if (!pending || pending.incident !== incident || !current || !ready || applied === incident) return
    applied = incident
    const { position } = pending
    pending = undefined
    options.confirmManual(...position)
    void options.calculate()
  }, { immediate: true })
}
