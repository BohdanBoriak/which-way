import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, ref } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import apiFixtures from '../../../contracts/examples/api.json?raw'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import type { Destination, Incident, RouteResult, ScenarioDetail } from '../api/types'
import type { ForecastData } from '../map/artifacts'
import { useCitizen } from './useCitizen'

const { cases } = JSON.parse(apiFixtures)
const manifest = JSON.parse(manifestFixture) as ForecastData['manifest']
const found = cases.route_found.response as RouteResult
const destination = cases.route_found.response.destination as Destination
const citizenApi = vi.hoisted(() => ({
  incident: vi.fn(), scenario: vi.fn(), route: vi.fn(), routeOptions: vi.fn(), artifacts: vi.fn(), confirmForecast: vi.fn(),
  published: { destinations: undefined as Destination[] | undefined },
}))
vi.mock('../api/operations', () => ({ api: citizenApi }))
vi.mock('../map/artifacts', () => ({
  forecastDestinations: () => citizenApi.published.destinations ?? [destination],
  loadForecastData: citizenApi.artifacts, confirmPublishedForecast: citizenApi.confirmForecast,
}))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

const mounted: Array<{ unmount: () => void }> = []
const unsupportedWalk = cases.walking_mode_not_supported.response as RouteResult
// Most cases below script the driving result; walking is unavailable unless a test says otherwise.
beforeEach(() => {
  citizenApi.routeOptions.mockImplementation(async (body: object, signal: AbortSignal) => {
    const driving = await citizenApi.route({ ...body, travel_mode: 'driving' }, signal) as RouteResult
    return { driving, walking: { ...unsupportedWalk, forecast_id: driving.forecast_id } }
  })
})
afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount()
  vi.resetAllMocks()
  citizenApi.published.destinations = undefined
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

async function activeCitizen(published = manifest) {
  citizenApi.incident.mockResolvedValue(cases.incident_active.response as Incident)
  citizenApi.scenario.mockResolvedValue({ ...cases.scenario_detail.response, scenario_type: published.scenario_type } as ScenarioDetail)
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
  it('routes a historical replay from a manually chosen point and keeps the requested origin for the access leg', async () => {
    if (found.status !== 'route_found') throw new Error('Expected a found route fixture')
    const real = { ...destination, provenance: 'observed', verification_status: 'unverified' } as const
    citizenApi.published.destinations = [real]
    const state = await activeCitizen({ ...manifest, scenario_type: 'historical' })
    state.confirmManual(24.0064, 49.0101)
    expect(state.start.value).toBe('manual')
    citizenApi.route.mockResolvedValueOnce({ ...found, destination: real, origin_attachment_m: 31.4 })
    await state.calculate()
    expect(citizenApi.route).toHaveBeenCalledWith(expect.objectContaining({
      origin: { type: 'Point', coordinates: [24.0064, 49.0101] },
    }), expect.anything())
    expect(state.routeError.value).toBe('')
    expect(state.route.value).toMatchObject({ status: 'route_found', origin_attachment_m: 31.4 })
    expect(state.routeOrigin.value).toEqual({ type: 'Point', coordinates: [24.0064, 49.0101] })
    state.confirmManual(24.01, 49.02)
    expect(state.route.value).toBeUndefined()
    expect(state.routeOrigin.value).toBeUndefined()
  })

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

  it('uses the exercise clock and prepared start without GPS and withholds unverified destinations', async () => {
    const getCurrentPosition = vi.fn()
    vi.stubGlobal('isSecureContext', true)
    vi.stubGlobal('navigator', { onLine: true, geolocation: { getCurrentPosition } })
    const state = await activeCitizen({ ...manifest, schema_version: '1.1' })
    state.confirmManual(23, 50)
    if (found.status !== 'route_found') throw new Error('Expected a found route fixture')
    citizenApi.route.mockResolvedValueOnce({
      ...found, destination: { ...found.destination, provenance: 'observed', verification_status: 'unverified' },
    })
    await state.calculate()
    expect(citizenApi.route).toHaveBeenCalledWith(expect.objectContaining({
      departure_time: '2026-11-27T12:00:00Z', origin: { type: 'Point', coordinates: [24.006, 49.01] },
    }), expect.anything())
    expect(getCurrentPosition).not.toHaveBeenCalled()
    expect(state.route.value).toBeUndefined()
    expect(state.routeError.value).toContain('destination could not be verified')
  })

  it('revalidates and recalculates the same model request after reconnecting', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValue(found)
    await state.calculate()
    window.dispatchEvent(new Event('offline'))
    expect(state.route.value).toBeUndefined()
    window.dispatchEvent(new Event('online'))
    await flushPromises()
    expect(citizenApi.confirmForecast).toHaveBeenCalledTimes(1)
    expect(citizenApi.route.mock.calls[1]?.[0]).toEqual(citizenApi.route.mock.calls[0]?.[0])
    expect(state.state.value).toBe('route_available')
  })

  it('rejects a response tagged with the wrong forecast ID', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValue({ ...found, forecast_id: 'wrong' })
    await state.calculate()
    expect(state.route.value).toBeUndefined()
    expect(state.routeError.value).toContain('different forecast')
  })

  it('withholds a structurally valid route whose destination coordinates differ from the published layer', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValue({ ...found, destination: { ...destination, position: { type: 'Point', coordinates: [24, 49] } } })
    await state.calculate()
    expect(state.route.value).toBeUndefined()
    expect(state.routeError.value).toContain('destination could not be verified')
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

  it.each(['incident', 'forecast'] as const)('withdraws guidance when %s revalidation fails', async (read) => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValueOnce(found)
    await state.calculate()
    expect(state.route.value?.status).toBe('route_found')
    const request = read === 'incident' ? citizenApi.incident : citizenApi.confirmForecast
    request.mockRejectedValueOnce(new ApiError('Cannot confirm the published result', 422))
    await state.refresh()
    expect(state.state.value).toBe('route_invalidated')
    expect(state.action.value.forecastReady).toBe(false)
    expect(state.route.value).toBeUndefined()
    expect(state.routeDeparture.value).toBe('')
    await state.calculate()
    expect(citizenApi.route).toHaveBeenCalledTimes(1)
  })

  it('departs a historical replay at the forecast reference time, like the operator route comparison', async () => {
    const state = await activeCitizen({ ...manifest, scenario_type: 'historical' })
    expect(state.departure.value).toBe(manifest.forecast_reference_time.slice(0, 19))
    citizenApi.published.destinations = [{ ...destination, provenance: 'observed', verification_status: 'unverified' }]
    citizenApi.route.mockResolvedValueOnce(cases.no_route.response)
    await state.calculate()
    expect(citizenApi.route).toHaveBeenCalledWith(expect.objectContaining({
      departure_time: manifest.forecast_reference_time,
    }), expect.anything())
  })

  it('locks the map to the frame at or before the requested departure', async () => {
    const state = await activeCitizen()
    state.departure.value = '2026-11-27T12:16:15'
    citizenApi.route.mockResolvedValueOnce({ ...found, estimated_arrival_time: '2026-11-27T12:21:15Z' })
    await state.calculate()
    expect(state.routeDeparture.value).toBe('2026-11-27T12:16:15Z')
    expect(state.offset.value).toBe(900)
  })

  it('requests a new position and time for every current-scenario route check', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-27T12:05:00Z'))
    let longitude = 24.01
    const getCurrentPosition = vi.fn((success) => success({ coords: { longitude, latitude: 49.01, accuracy: 15 }, timestamp: Date.now() }))
    vi.stubGlobal('isSecureContext', true)
    vi.stubGlobal('navigator', { onLine: true, geolocation: { getCurrentPosition } })
    const state = await activeCitizen({ ...manifest, scenario_type: 'current' })
    citizenApi.route.mockResolvedValue(cases.no_route.response)
    await state.calculate()
    longitude = 24.03
    vi.setSystemTime(new Date('2026-11-27T12:06:00Z'))
    await state.calculate()
    expect(getCurrentPosition).toHaveBeenCalledTimes(2)
    expect(getCurrentPosition).toHaveBeenLastCalledWith(expect.any(Function), expect.any(Function), expect.objectContaining({ maximumAge: 0 }))
    expect(citizenApi.route.mock.calls.map(([body]) => [body.departure_time, body.origin.coordinates])).toEqual([
      ['2026-11-27T12:05:00.000Z', [24.01, 49.01]], ['2026-11-27T12:06:00.000Z', [24.03, 49.01]],
    ])
  })
})

describe('car and walking alternatives', () => {
  it('requests both modes once, selects the better one and switches the drawn route', async () => {
    if (found.status !== 'route_found') throw new Error('Expected a found route fixture')
    const state = await activeCitizen()
    const walk = { ...cases.route_found_walking.response, destination } as RouteResult
    const blocked = { ...cases.no_route.response, travel_mode: 'driving' } as RouteResult
    citizenApi.routeOptions.mockResolvedValueOnce({ driving: blocked, walking: walk })
    await state.calculate()
    expect(citizenApi.routeOptions).toHaveBeenCalledTimes(1)
    expect(citizenApi.routeOptions.mock.calls[0]![0]).not.toHaveProperty('travel_mode')
    expect(state.travelMode.value).toBe('walking')
    expect(state.route.value).toBe(walk)
    expect(state.state.value).toBe('route_available')
    state.selectTravelMode('driving')
    expect(state.route.value).toBe(blocked)
    expect(state.state.value).toBe('no_route')
  })

  it('keeps the car and refuses to select walking where it is not supported', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValueOnce(found)
    await state.calculate()
    expect(state.travelMode.value).toBe('driving')
    state.selectTravelMode('walking')
    expect(state.travelMode.value).toBe('driving')
    expect(state.route.value).toBe(found)
  })
})

describe('safe point destinations (walking contract v0.5)', () => {
  const end = (found as Extract<RouteResult, { status: 'route_found' }>).geometry.coordinates.at(-1)!
  const safePoint = { destination_id: 'safe_point_77', name: 'Safe point · 1.4 km from the fire', source: destination.source,
    provenance: 'synthetic', verification_status: 'demonstration', kind: 'safe_point', position: { type: 'Point', coordinates: end } } as const

  it('accepts a safe point that ends the route although it is not published', async () => {
    citizenApi.published.destinations = []
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValue({ ...found, destination: safePoint })
    await state.calculate()
    expect(state.routeError.value).toBe('')
    expect(state.state.value).toBe('route_available')
  })

  it('withholds a safe point whose position is not the route end', async () => {
    const state = await activeCitizen()
    citizenApi.route.mockResolvedValue({ ...found, destination: { ...safePoint, position: { type: 'Point', coordinates: [24, 49] } } })
    await state.calculate()
    expect(state.route.value).toBeUndefined()
    expect(state.routeError.value).toContain('destination could not be verified')
  })
})
