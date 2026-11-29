import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import apiFixtures from '../../../contracts/examples/api.json?raw'
import CitizenHome from './CitizenHome.vue'

const mapState = vi.hoisted(() => ({ failed: false }))
vi.mock('../map/LocationMap.vue', async () => {
  const { defineComponent, h, onMounted } = await import('vue')
  return { __esModule: true, default: defineComponent({
    props: ['location', 'selecting', 'observations'],
    emits: ['ready', 'unavailable', 'selected'],
    setup(props, { emit }) {
      onMounted(() => emit(mapState.failed ? 'unavailable' : 'ready'))
      return () => props.selecting ? h('button', { onClick: () => emit('selected', [24.018, 49.026]) }, 'Tap map') : null
    },
  }) }
})

const mounted: Array<{ unmount: () => void }> = []
const { cases } = JSON.parse(apiFixtures)
const sample = (accuracy: number) => ({
  coords: { longitude: 24.006, latitude: 49.01, accuracy }, timestamp: Date.UTC(2026, 10, 27, 12),
})
const firms = {
  provider: 'nasa_firms', attribution: 'NASA FIRMS', max_observation_age_s: 86_400, latest_observation_at: '2026-11-27T11:55:00Z',
  sources: [{ source_id: 'viirs_source', name: 'NASA FIRMS VIIRS', status: 'current', updated_at: '2026-11-27T11:55:00Z',
    dataset_reference: 'NASA VIIRS' }],
}
const manualAssessment = {
  position_source: 'manual', assessed_at: '2026-11-27T12:00:00Z', search_radius_m: 20_000, effective_search_radius_m: 20_000,
  observation_data: firms, observation_count: 0, observations: [], incident_id: null, forecast_id: null, first_hazard_at: null,
  limitations: ['Coverage is limited.'],
}

async function renderHome(state?: PermissionState, getCurrentPosition?: Geolocation['getCurrentPosition'], secure = true) {
  const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response(null, { status: 503 }))
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('isSecureContext', secure)
  vi.stubGlobal('navigator', {
    permissions: state ? { query: vi.fn(async () => ({ state })) } : undefined,
    geolocation: getCurrentPosition ? { getCurrentPosition } : undefined,
  })
  const wrapper = mount(CitizenHome, { global: { stubs: { RouterLink: RouterLinkStub } } })
  mounted.push(wrapper)
  await flushPromises()
  return { wrapper, fetch }
}

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount()
  vi.unstubAllGlobals()
  mapState.failed = false
})

describe('Citizen location screen', () => {
  it.each(['prompt', 'denied'] as const)('never asks for the location on load when permission is %s', async (state) => {
    const getPosition = vi.fn((success) => success(sample(18)))
    const { wrapper, fetch } = await renderHome(state, getPosition)
    expect(getPosition).not.toHaveBeenCalled()
    expect(fetch).not.toHaveBeenCalled()
    if (state === 'prompt') {
      await wrapper.get('.citizen-home__primary').trigger('click')
      await flushPromises()
      expect(getPosition).toHaveBeenCalledOnce()
      expect(wrapper.text()).toContain('Current location available')
    }
  })

  it('assesses a quick position when permission is already granted and shows unavailable on API failure', async () => {
    const getPosition = vi.fn((success) => success(sample(18)))
    const { wrapper, fetch } = await renderHome('granted', getPosition)
    expect(getPosition).toHaveBeenCalledWith(expect.any(Function), expect.any(Function),
      { maximumAge: 30_000, timeout: 5_000, enableHighAccuracy: false })
    expect(wrapper.text()).toContain('Current location available')
    expect(wrapper.text()).toContain('49.01000°, 24.00600°')
    expect(wrapper.text()).toContain('±18 m')
    expect(wrapper.text()).toContain('Position recorded')
    expect(wrapper.text()).toContain('Location assessment unavailable')
    expect(fetch).toHaveBeenCalledOnce()
    expect(fetch).toHaveBeenCalledWith('/api/location/assessment', expect.objectContaining({
      method: 'POST', cache: 'no-store',
      body: JSON.stringify({ position: { type: 'Point', coordinates: [24.006, 49.01] }, source: 'geolocation',
        accuracy_m: 18, observed_at: '2026-11-27T12:00:00.000Z' }),
    }))
  })

  it('keeps the manual map selection available when permission is denied', async () => {
    const getPosition = vi.fn()
    const { wrapper, fetch } = await renderHome('denied', getPosition)
    fetch.mockResolvedValueOnce(Response.json({
      ...manualAssessment,
      status: 'nearby_observations',
      reason: null,
      observation_count: 1,
      observations: [{
        observation_id: 'viirs_1', observation_type: 'thermal_anomaly', provenance: 'observed',
        source_id: 'viirs_source', confidence: 'nominal', frp_mw: null,
        position: { type: 'Point', coordinates: [24.03, 49.03] }, observed_at: '2026-11-27T11:55:00Z', distance_m: 990,
      }],
    }))
    expect(wrapper.text()).toContain('Location permission was denied')
    expect(wrapper.text()).toContain('Waiting for a location')
    expect(getPosition).not.toHaveBeenCalled()
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Map point selected')
    expect(wrapper.text()).toContain('49.02600°, 24.01800°')
    expect(wrapper.text()).not.toContain('Estimated accuracy')
    expect(wrapper.text()).toContain('Satellite heat detections nearby')
    expect(wrapper.text()).not.toContain('Nearby satellite thermal anomalies')
    expect(wrapper.text()).toContain('NASA FIRMS')
    expect(fetch).toHaveBeenCalledWith('/api/location/assessment', expect.objectContaining({
      method: 'POST', body: expect.stringContaining('"source":"manual","accuracy_m":null'),
    }))
  })

  it('does not describe a close low confidence detection as beyond the threat radius', async () => {
    const { wrapper, fetch } = await renderHome('denied', vi.fn())
    fetch.mockResolvedValueOnce(Response.json({
      ...manualAssessment, status: 'nearby_observations', reason: null, observation_count: 1,
      observations: [{
        observation_id: 'viirs_low', observation_type: 'thermal_anomaly', provenance: 'observed',
        source_id: 'viirs_source', confidence: 'low', frp_mw: null,
        position: { type: 'Point', coordinates: [24.019, 49.027] }, observed_at: '2026-11-27T11:55:00Z', distance_m: 400,
      }],
    }))
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.citizen-home__no-threat').text()).toContain('No recent nominal or high confidence satellite detection')
    expect(wrapper.text()).not.toContain('beyond')
    expect(wrapper.text()).not.toContain('Check a route from here')
  })

  it('reports unverified FIRMS coverage without implying the location is safe', async () => {
    const { wrapper, fetch } = await renderHome('denied', vi.fn())
    fetch.mockResolvedValueOnce(Response.json({
      ...manualAssessment, status: 'insufficient_coverage', reason: 'coverage_unverified',
    }))
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Coverage is unconfirmed')
    expect(wrapper.text()).not.toContain('No known active hazards')
  })

  it('supports an explicit location request and reports low accuracy and refresh', async () => {
    const getPosition = vi.fn().mockImplementationOnce((success) => success(sample(480)))
      .mockImplementationOnce((_, fail) => fail({ code: 3 }))
      .mockImplementationOnce((success) => success(sample(15)))
    const { wrapper } = await renderHome(undefined, getPosition)
    expect(getPosition).not.toHaveBeenCalled()
    await wrapper.get('.citizen-home__primary').trigger('click')
    await flushPromises()
    expect(getPosition).toHaveBeenNthCalledWith(2, expect.any(Function), expect.any(Function),
      { maximumAge: 0, timeout: 10_000, enableHighAccuracy: true })
    expect(wrapper.text()).toContain('Location accuracy is low')
    expect(wrapper.get('.citizen-home__primary').text()).toBe('Update my location')
    await wrapper.get('.citizen-home__primary').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('±15 m')
    expect(wrapper.text()).not.toContain('Location accuracy is low')
  })

  it('keeps a manually selected point when a precise position arrives late', async () => {
    let refine!: PositionCallback
    const getPosition = vi.fn()
      .mockImplementationOnce((success) => success(sample(480)))
      .mockImplementationOnce((success) => { refine = success })
    const { wrapper } = await renderHome('granted', getPosition)
    expect(wrapper.text()).toContain('Improving location accuracy')
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    refine(sample(15) as GeolocationPosition)
    await flushPromises()
    expect(wrapper.text()).toContain('Map point selected')
    expect(wrapper.text()).toContain('49.02600°, 24.01800°')
  })

  it('aborts an older assessment and ignores its late result after changing positions', async () => {
    const { wrapper, fetch } = await renderHome('denied', vi.fn())
    let finishFirst!: (reply: Response) => void
    fetch.mockImplementationOnce(() => new Promise((resolve) => { finishFirst = resolve }))
      .mockResolvedValueOnce(Response.json({ ...cases.location_coverage_unverified.response, position_source: 'manual' }))
    for (let selection = 0; selection < 2; selection++) {
      await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
      await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
      if (selection === 0) expect(wrapper.text()).toContain('Checking your location')
    }
    expect(fetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(true)
    finishFirst(Response.json({ ...cases.location_active_hazard.response, position_source: 'manual' }))
    await flushPromises()
    expect(wrapper.text()).toContain('Coverage is unconfirmed, so hazards may still be present.')
    expect(wrapper.findAllComponents(RouterLinkStub).some((item) => item.text() === 'View incident map')).toBe(false)
  })

  it('shows the backend incident link exclusively for a validated active hazard', async () => {
    const { wrapper, fetch } = await renderHome('denied', vi.fn())
    const response = cases.location_active_hazard.response
    fetch.mockResolvedValueOnce(Response.json({ ...response, position_source: 'manual' }))
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    await flushPromises()
    const link = wrapper.findAllComponents(RouterLinkStub).find((item) => item.text() === 'View incident map')
    expect(link?.props('to')).toEqual({ name: 'citizen', query: { incident_id: response.incident_id } })
  })

  it('describes returned thermal observations, attribution and the marker limit without offering an incident', async () => {
    const { wrapper, fetch } = await renderHome('denied', vi.fn())
    const response = cases.location_nearby_observations.response
    fetch.mockResolvedValueOnce(Response.json({ ...response, position_source: 'manual', observation_count: 12 }))
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Satellite thermal anomalies found nearby: 12')
    expect(wrapper.text()).toContain('The list and map include the 2 nearest anomalies out of 12 found.')
    expect(wrapper.text()).toContain('from your selected location')
    expect(wrapper.text()).toContain('Source: NASA FIRMS VIIRS NOAA-20 NRT')
    expect(wrapper.text()).toContain('Satellite detection confidence: nominal')
    expect(wrapper.text()).toContain(response.observation_data.attribution)
    expect(wrapper.get('time').attributes('datetime')).toBe(response.observations[0].observed_at)
    expect(wrapper.text()).not.toContain('View incident map')
  })

  it.each([
    [1, 'Location permission was denied'],
    [2, 'Your location could not be obtained'],
    [3, 'Getting your location took too long'],
  ])('reports browser geolocation error %s while retaining the location screen', async (code, message) => {
    let fail: ((error: GeolocationPositionError) => void) | undefined
    const { wrapper } = await renderHome('granted', vi.fn((_, error) => { fail = error }))
    expect(wrapper.text()).toContain('Obtaining your location')
    fail?.({ code } as GeolocationPositionError)
    await flushPromises()
    if (code !== 1) fail?.({ code } as GeolocationPositionError)
    await flushPromises()
    expect(wrapper.text()).toContain(message)
    expect(wrapper.text()).toContain('Waiting for a location')
  })

  it.each([
    [true, 'This browser does not support geolocation'],
    [false, 'Geolocation requires a secure connection'],
  ])('reports unsupported geolocation or insecure contexts', async (secure, message) => {
    const { wrapper } = await renderHome(undefined, undefined, secure)
    expect(wrapper.text()).toContain(message)
    expect(wrapper.get('a[href="/operator"]').text()).toBe('Operator login')
  })

  it('offers typed coordinates when the map cannot render and location is unavailable, with validation', async () => {
    mapState.failed = true
    const { wrapper, fetch } = await renderHome(undefined, undefined)
    fetch.mockResolvedValueOnce(Response.json({ ...manualAssessment, status: 'insufficient_coverage', reason: 'coverage_unverified' }))
    expect(wrapper.text()).toContain('Location is unavailable. Enter coordinates instead.')
    expect(wrapper.findAll('button').some((button) => button.text() === 'Choose on map')).toBe(false)
    await wrapper.findAll('button').find((button) => button.text() === 'Enter coordinates')!.trigger('click')
    const form = wrapper.get('form.manual-coordinates')
    await form.get('input[name=latitude]').setValue('95')
    await form.get('input[name=longitude]').setValue('30.5')
    await form.trigger('submit')
    expect(wrapper.get('[role=alert]').text()).toContain('latitude between -90 and 90')
    expect(form.get('input[name=latitude]').attributes('aria-invalid')).toBe('true')
    expect(fetch).not.toHaveBeenCalled()
    await form.get('input[name=latitude]').setValue('50,4501')
    await form.get('input[name=longitude]').setValue('abc')
    await form.trigger('submit')
    expect(wrapper.get('[role=alert]').text()).toContain('longitude between -180 and 180')
    await form.get('input[name=longitude]').setValue('30.5234')
    await form.trigger('submit')
    await flushPromises()
    expect(wrapper.find('form.manual-coordinates').exists()).toBe(false)
    expect(wrapper.text()).toContain('Map point selected')
    expect(wrapper.text()).toContain('50.45010°, 30.52340°')
    expect(fetch).toHaveBeenCalledWith('/api/location/assessment', expect.objectContaining({
      body: expect.stringContaining('"coordinates":[30.5234,50.4501]'),
    }))
  })

  it('keeps the map selection when the map renders', async () => {
    const { wrapper } = await renderHome('denied', vi.fn())
    expect(wrapper.findAll('button').some((button) => button.text() === 'Enter coordinates')).toBe(false)
    expect(wrapper.text()).toContain('Location permission was denied. Choose a point on the map.')
  })
})
