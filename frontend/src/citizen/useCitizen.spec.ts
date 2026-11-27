import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import apiFixtures from '../../../contracts/examples/api.json?raw'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import type { Incident, RouteResult, ScenarioDetail } from '../api/types'
import type { ForecastData } from '../map/artifacts'
import { useCitizen } from './useCitizen'

const { cases } = JSON.parse(apiFixtures)
const manifest = JSON.parse(manifestFixture) as ForecastData['manifest']
const found = cases.route_found.response as RouteResult
const citizenApi = vi.hoisted(() => ({
  incident: vi.fn(), scenario: vi.fn(), route: vi.fn(), artifacts: vi.fn(),
}))
vi.mock('../api/operations', () => ({ api: citizenApi }))
vi.mock('../map/artifacts', () => ({ forecastDestinations: () => [], loadForecastData: citizenApi.artifacts }))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

const mounted: Array<{ unmount: () => void }> = []
afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount()
  vi.resetAllMocks()
})

async function activeCitizen(published = manifest) {
  citizenApi.incident.mockResolvedValue(cases.incident_active.response as Incident)
  citizenApi.scenario.mockResolvedValue(cases.scenario_detail.response as ScenarioDetail)
  citizenApi.artifacts.mockResolvedValue({ manifest: published, layers: [] })
  let state!: ReturnType<typeof useCitizen>
  mounted.push(mount(defineComponent({
    setup() {
      state = useCitizen(ref(manifest.incident_id))
      return () => null
    },
  })))
  await flushPromises()
  return state
}

describe('citizen routing', () => {
  it('refreshes the pinned forecast and ignores a late route from the old forecast', async () => {
    const state = await activeCitizen()
    const first = deferred<RouteResult>()
    const second = deferred<RouteResult>()
    citizenApi.route.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    void state.calculate()
    expect(citizenApi.route).toHaveBeenCalledWith(expect.objectContaining({
      forecast_id: manifest.forecast_id, travel_mode: 'driving',
    }), expect.anything())

    const forecast_id = 'forecast_new'
    citizenApi.incident.mockResolvedValue({ ...cases.incident_active.response, forecast_id })
    citizenApi.artifacts.mockResolvedValue({ manifest: { ...manifest, forecast_id }, layers: [] })
    await state.refresh()
    expect(state.route.value).toBeUndefined()
    expect(citizenApi.route).toHaveBeenLastCalledWith(expect.objectContaining({ forecast_id }), expect.anything())
    second.resolve({ ...cases.no_route.response, forecast_id } as RouteResult)
    first.resolve(found)
    await flushPromises()
    expect(state.route.value).toMatchObject({ forecast_id, status: 'no_route' })
  })

  it('clears the overlay when inputs change and retains an explicit insufficient-data outcome', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValueOnce(found).mockResolvedValueOnce(cases.insufficient_data.response)
    await state.calculate()
    expect(state.route.value?.status).toBe('route_found')
    state.departure.value = '2026-11-27T12:35:00'
    expect(state.route.value).toBeUndefined()
    await state.calculate()
    expect(state.route.value?.status).toBe('insufficient_data')
  })

  it('rejects a response tagged with the wrong forecast ID', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValue({ ...found, forecast_id: 'wrong' })
    await state.calculate()
    expect(state.route.value).toBeUndefined()
    expect(state.routeError.value).toContain('different forecast')
  })

  it('withdraws live guidance on loss of connection and rejects the late route request', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValueOnce(found)
    await state.calculate()
    expect(state.state.value).toBe('route_available')
    const pending = deferred<RouteResult>()
    citizenApi.route.mockReturnValueOnce(pending.promise)
    void state.calculate()
    window.dispatchEvent(new Event('offline'))
    pending.resolve(found)
    await flushPromises()
    expect(state.state.value).toBe('connection_lost')
    expect(state.route.value).toBeUndefined()
  })

  it('blocks routing when the current forecast window has already ended', async () => {
    const state = await activeCitizen({ ...manifest, scenario_type: 'current', forecast_reference_time: '2000-01-01T00:00:00Z' })
    expect(state.state.value).toBe('data_stale')
    await state.calculate()
    expect(citizenApi.route).not.toHaveBeenCalled()
  })
})
