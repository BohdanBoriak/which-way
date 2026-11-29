import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { createLiveScenario, liveScenarioErrorMessage } from '../api/liveScenario'
import LiveFireStart from './LiveFireStart.vue'

vi.mock('../api/operations', () => ({
  api: {
    liveFires: vi.fn(async () => ({
      status: 'available', reason: null, attribution: 'NASA FIRMS', sources: [], latestObservationAt: null, count: 2, truncated: false,
      hotspots: [
        { coordinates: [30.51, 50.41], sourceId: 'viirs', observedAt: '2026-11-29T10:00:00Z', confidence: 'high', frpMw: 12 },
        { coordinates: [24.01, 49.01], sourceId: 'viirs', observedAt: '2026-11-29T09:00:00Z', confidence: 'nominal', frpMw: 3 },
      ],
    })),
  },
}))

const failure = (status: number, code: string, message = 'Provider failed.') =>
  Response.json({ error: { code, message } }, { status })
const scenario = { scenario_id: 'scenario_live_1', scenario_type: 'current' }

afterEach(() => vi.unstubAllGlobals())

describe('live fire start', () => {
  it('explains a road data timeout, keeps the detection selected and retries it', async () => {
    const fetch = vi.fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(failure(502, 'road_data_unavailable'))
      .mockResolvedValueOnce(Response.json(scenario))
    vi.stubGlobal('fetch', fetch)
    const wrapper = mount(LiveFireStart)
    await wrapper.findAll('button').find((button) => button.text() === 'Find detections')!.trigger('click')
    await flushPromises()
    const items = wrapper.findAll('li')
    await items[1]!.get('button').trigger('click')
    await flushPromises()
    expect(wrapper.get('[role=alert]').text()).toBe('Road data (OpenStreetMap) is temporarily unavailable. Try again in a minute.')
    expect(wrapper.text()).not.toContain('The service could not complete the request')
    const selected = wrapper.findAll('li')[1]!
    expect(selected.attributes('aria-current')).toBe('true')
    expect(wrapper.findAll('li')[0]!.attributes('aria-current')).toBeUndefined()
    const retry = selected.findAll('button').find((button) => button.text() === 'Retry')!
    await retry.trigger('click')
    await flushPromises()
    const bodies = fetch.mock.calls.map((call) => JSON.parse(String(call[1]?.body)).position.coordinates)
    expect(bodies[1]).toEqual(bodies[0])
    expect(wrapper.emitted('created')?.[0]).toEqual([scenario])
    expect(wrapper.find('[role=alert]').exists()).toBe(false)
  })

  it.each([
    [502, 'weather_data_unavailable', 'Weather data (Open-Meteo) is temporarily unavailable'],
    [422, 'no_live_road_network', 'no drivable road network'],
    [422, 'no_live_destinations', 'No suitable destinations'],
    [409, 'live_scenario_limit', 'limit for live forecast areas is reached'],
    [422, 'invalid_live_inputs', 'did not pass validation'],
  ])('maps a %s %s error to a specific message', async (status, code, text) => {
    vi.stubGlobal('fetch', vi.fn(async () => failure(status, code)))
    const error = await createLiveScenario([30.5, 50.4]).catch((caught: unknown) => caught)
    expect(error).toMatchObject({ name: 'ApiError', status, code })
    expect(liveScenarioErrorMessage(error)).toContain(text)
  })

  it('keeps the error code of a 5xx envelope but never shows its raw message', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => failure(502, 'road_data_unavailable', 'Traceback internals')))
    const error = await createLiveScenario([30.5, 50.4]).catch((caught: unknown) => caught) as ApiError
    expect(error.code).toBe('road_data_unavailable')
    expect(error.message).not.toContain('Traceback')
    expect(liveScenarioErrorMessage(new ApiError('Generic.', 500, 'unknown_code'))).toBe('Generic.')
  })
})
