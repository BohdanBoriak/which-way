import type { FeatureCollection, Point } from 'geojson'
import type { Bbox, LiveFires } from '../api/liveFires'

export const MAX_BBOX_SPAN = 30
export const LIVE_FIRES_DEBOUNCE_MS = 600

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value))

/**
 * Fit a viewport into the bbox the API accepts: at most 30 degrees per side around the viewport centre, inside
 * -180..180 and -90..90, rounded outward to 0.01 degree so that small pans reuse cached responses.
 */
export function clampBbox([west, south, east, north]: Bbox): Bbox | undefined {
  if (![west, south, east, north].every(Number.isFinite)) return
  const half = MAX_BBOX_SPAN / 2 - 0.01
  const centerLon = (west + east) / 2
  const centerLat = (south + north) / 2
  const w = clamp(Math.max(west, centerLon - half), -180, 180)
  const e = clamp(Math.min(east, centerLon + half), -180, 180)
  const s = clamp(Math.max(south, centerLat - half), -90, 90)
  const n = clamp(Math.min(north, centerLat + half), -90, 90)
  const box: Bbox = [
    Math.max(-180, Math.floor(w * 100) / 100), Math.max(-90, Math.floor(s * 100) / 100),
    Math.min(180, Math.ceil(e * 100) / 100), Math.min(90, Math.ceil(n * 100) / 100),
  ]
  return box[0] < box[2] && box[1] < box[3] ? box : undefined
}

export type LiveFiresResult = LiveFires | { status: 'unavailable'; reason: 'request_failed' }

/**
 * Debounced viewport loader. A new viewport aborts the request in flight, so only the latest viewport is drawn.
 * Failures become a quiet unavailable result; aborted requests report nothing.
 */
export function liveFiresLoader(
  load: (bbox: Bbox, signal: AbortSignal) => Promise<LiveFires>,
  onResult: (result: LiveFiresResult) => void,
  delayMs = LIVE_FIRES_DEBOUNCE_MS,
) {
  let timer: ReturnType<typeof setTimeout> | undefined
  let controller: AbortController | undefined
  let pending: string | undefined
  let shown: string | undefined

  function cancel() {
    if (timer !== undefined) clearTimeout(timer)
    timer = undefined
    controller?.abort()
    controller = undefined
    pending = undefined
  }

  function run(bbox: Bbox, key: string) {
    const current = new AbortController()
    controller = current
    load(bbox, AbortSignal.any([current.signal, AbortSignal.timeout(30_000)])).then((result) => {
      if (current.signal.aborted) return
      shown = key
      onResult(result)
    }, () => {
      if (current.signal.aborted) return
      shown = undefined
      onResult({ status: 'unavailable', reason: 'request_failed' })
    }).finally(() => {
      if (controller !== current) return
      controller = undefined
      pending = undefined
    })
  }

  return {
    /**
     * Request the viewport after the debounce delay, or at once with immediate. The viewport already requested or
     * shown is skipped unless force is set, which a periodic refresh uses.
     */
    request(viewport: Bbox, { immediate = false, force = false } = {}) {
      const bbox = clampBbox(viewport)
      if (!bbox) return
      const key = bbox.join(',')
      if (key === pending) return
      cancel()
      if (key === shown && !force) return
      pending = key
      if (immediate) run(bbox, key)
      else timer = setTimeout(() => {
        timer = undefined
        run(bbox, key)
      }, delayMs)
    },
    dispose: cancel,
  }
}

export function liveFiresGeometry(result?: LiveFiresResult): FeatureCollection<Point> {
  const hotspots = result && 'hotspots' in result ? result.hotspots : []
  return {
    type: 'FeatureCollection',
    features: hotspots.map(({ coordinates, confidence, frpMw, observedAt }) => ({
      type: 'Feature', geometry: { type: 'Point', coordinates }, properties: { confidence, frp_mw: frpMw ?? 0, observed_at: observedAt },
    })),
  }
}
