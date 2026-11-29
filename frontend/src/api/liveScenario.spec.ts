import { afterEach, describe, expect, it, vi } from 'vitest'
import { createLiveScenario, groupHotspots } from './liveScenario'

afterEach(() => vi.unstubAllGlobals())

describe('live scenario', () => {
  it('groups nominal and high confidence hotspots by cell', () => {
    const groups = groupHotspots([
      { coordinates: [30.51, 50.43], sourceId: 'a', observedAt: '2026-11-28T10:00:00Z', confidence: 'nominal', frpMw: 2 },
      { coordinates: [30.52, 50.44], sourceId: 'a', observedAt: '2026-11-28T11:00:00Z', confidence: 'high', frpMw: 9 },
      { coordinates: [31.5, 51.5], sourceId: 'a', observedAt: '2026-11-28T12:00:00Z', confidence: 'low', frpMw: 50 },
    ])
    expect(groups).toEqual([{ position: [30.52, 50.44], count: 2, latest: '2026-11-28T11:00:00Z', maxFrpMw: 9 }])
  })

  it('posts the position and rejects non-current results', async () => {
    const fetch = vi.fn(async () => new Response(JSON.stringify({ scenario_id: 'scenario_live_x', scenario_type: 'current' }), { status: 201 }))
    vi.stubGlobal('fetch', fetch)
    await expect(createLiveScenario([30.5, 50.4])).resolves.toMatchObject({ scenario_id: 'scenario_live_x' })
    expect(JSON.parse((fetch.mock.calls[0] as unknown as [string, RequestInit])[1].body as string))
      .toEqual({ position: { type: 'Point', coordinates: [30.5, 50.4] } })
    fetch.mockImplementation(async () => new Response(JSON.stringify({ scenario_id: 'x', scenario_type: 'synthetic' }), { status: 201 }))
    await expect(createLiveScenario([30.5, 50.4])).rejects.toThrow('could not be verified')
  })
})
