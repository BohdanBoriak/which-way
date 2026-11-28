import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Bbox, LiveFires } from '../api/liveFires'
import { clampBbox, liveFiresGeometry, liveFiresLoader } from './liveFires'

const layer = (count = 0): LiveFires => ({
  status: 'available', reason: null, attribution: 'NASA FIRMS', sources: [], latestObservationAt: null, count,
  truncated: false, hotspots: Array.from({ length: count }, (_, index) => ({
    coordinates: [30 + index, 50], sourceId: 'firms_viirs_noaa20_nrt', observedAt: '2026-11-27T11:00:00Z',
    confidence: 'high', frpMw: index ? 5 : null,
  })),
})

describe('clampBbox', () => {
  it('keeps a small viewport and rounds outward', () => {
    expect(clampBbox([24.0123, 48.9876, 25.5555, 49.4444])).toEqual([24.01, 48.98, 25.56, 49.45])
  })

  it('limits each side to 30 degrees around the centre', () => {
    const box = clampBbox([-40, 10, 60, 80])!
    expect(box[2] - box[0]).toBeLessThanOrEqual(30)
    expect(box[3] - box[1]).toBeLessThanOrEqual(30)
    expect((box[0] + box[2]) / 2).toBeCloseTo(10, 1)
    expect((box[1] + box[3]) / 2).toBeCloseTo(45, 1)
  })

  it('clips a wrapped world view to valid longitudes and latitudes', () => {
    const box = clampBbox([170, 80, 200, 95])!
    expect(box[0]).toBeGreaterThanOrEqual(-180)
    expect(box[2]).toBeLessThanOrEqual(180)
    expect(box[3]).toBeLessThanOrEqual(90)
    expect(box[0] < box[2] && box[1] < box[3]).toBe(true)
  })

  it('rejects non-finite and empty viewports', () => {
    expect(clampBbox([NaN, 0, 1, 1])).toBeUndefined()
    expect(clampBbox([200, 0, 210, 1])).toBeUndefined()
  })
})

describe('liveFiresLoader', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  const A: Bbox = [24, 48, 26, 50]
  const B: Bbox = [30, 48, 32, 50]

  it('debounces viewport changes and requests only the last one', async () => {
    const load = vi.fn(async (_bbox: Bbox, _signal: AbortSignal) => layer(1))
    const results = vi.fn()
    const loader = liveFiresLoader(load, results, 600)
    loader.request(A)
    vi.advanceTimersByTime(300)
    loader.request(B)
    vi.advanceTimersByTime(599)
    expect(load).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(load).toHaveBeenCalledOnce()
    expect(load.mock.calls[0]?.[0]).toEqual([30, 48, 32, 50])
    await vi.runAllTimersAsync()
    expect(results).toHaveBeenCalledWith(layer(1))
    loader.dispose()
  })

  it('aborts the request in flight when the viewport changes and ignores its result', async () => {
    const signals: AbortSignal[] = []
    const resolvers: ((value: LiveFires) => void)[] = []
    const load = vi.fn((_: Bbox, signal: AbortSignal) => {
      signals.push(signal)
      return new Promise<LiveFires>((resolve) => { resolvers.push(resolve) })
    })
    const results = vi.fn()
    const loader = liveFiresLoader(load, results, 600)
    loader.request(A, { immediate: true })
    loader.request(B)
    expect(signals[0]?.aborted).toBe(true)
    resolvers[0]?.(layer(2))
    vi.advanceTimersByTime(600)
    resolvers[1]?.(layer(1))
    await vi.runAllTimersAsync()
    expect(results).toHaveBeenCalledOnce()
    expect(results).toHaveBeenCalledWith(layer(1))
    loader.dispose()
  })

  it('skips the viewport already shown unless forced, and cancels a pending move back to it', async () => {
    const load = vi.fn(async () => layer(0))
    const loader = liveFiresLoader(load, vi.fn(), 600)
    loader.request(A, { immediate: true })
    await vi.runAllTimersAsync()
    loader.request(A)
    vi.advanceTimersByTime(600)
    expect(load).toHaveBeenCalledOnce()
    loader.request(B)
    loader.request(A)
    vi.advanceTimersByTime(600)
    expect(load).toHaveBeenCalledOnce()
    loader.request(A, { immediate: true, force: true })
    expect(load).toHaveBeenCalledTimes(2)
    loader.dispose()
  })

  it('reports a failed request as a quiet unavailable result', async () => {
    const results = vi.fn()
    const loader = liveFiresLoader(async () => { throw new Error('offline') }, results)
    loader.request(A, { immediate: true })
    await vi.runAllTimersAsync()
    expect(results).toHaveBeenCalledWith({ status: 'unavailable', reason: 'request_failed' })
  })

  it('reports nothing after dispose', async () => {
    const results = vi.fn()
    const loader = liveFiresLoader(async () => layer(1), results)
    loader.request(A)
    loader.dispose()
    await vi.runAllTimersAsync()
    expect(results).not.toHaveBeenCalled()
  })
})

it('maps hotspots to GeoJSON with numeric frp for styling', () => {
  expect(liveFiresGeometry(layer(2)).features.map((item) => item.properties)).toEqual([
    { confidence: 'high', frp_mw: 0, observed_at: '2026-11-27T11:00:00Z' },
    { confidence: 'high', frp_mw: 5, observed_at: '2026-11-27T11:00:00Z' },
  ])
  expect(liveFiresGeometry({ status: 'unavailable', reason: 'request_failed' }).features).toEqual([])
  expect(liveFiresGeometry().features).toEqual([])
})
