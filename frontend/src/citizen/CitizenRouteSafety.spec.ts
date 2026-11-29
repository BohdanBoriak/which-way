import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref, shallowRef } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import type { RouteOptions, RouteResult } from '../api/types'
import { historicalScenario } from '../operator/__fixtures__/historicalScenario'
import { createAppRouter } from '../router'
import CitizenView from './CitizenView.vue'

// An unsafe found route must stay reviewable but never startable; refusals name a shared reason once.
const manifest = { ...JSON.parse(manifestFixture), scenario_type: 'historical' }
const unsafeDrive: RouteResult = {
  forecast_id: manifest.forecast_id, travel_mode: 'driving', status: 'route_found', warnings: [],
  risk: { level: 'unsafe', reasons: [{ code: 'destination_at_risk', severity: 'unsafe', message: 'Fire may reach Ivankiv.' }] },
  geometry: { type: 'LineString', coordinates: [[30.0512, 51.3871], [29.8912, 50.9365]] },
  destination: historicalScenario.evacuation_points[0]!,
  distance_m: 3900, duration_s: 689, estimated_arrival_time: '2020-04-05T09:11:29Z',
}
const noRoute = (mode: 'driving' | 'walking'): RouteResult => ({
  forecast_id: manifest.forecast_id, travel_mode: mode, status: 'no_route', warnings: [], reason: 'Blocked.',
  risk: { level: 'unsafe', reasons: [{ code: 'no_route', severity: 'unsafe', message: 'Blocked.' }] },
})
const scene = vi.hoisted(() => ({ kind: 'unsafe' as 'unsafe' | 'refusal' }))
const dispatch = vi.hoisted(() => vi.fn())

vi.mock('./useCitizen', () => ({
  useCitizen: () => {
    const refusal = scene.kind === 'refusal'
    const options = (refusal ? { driving: noRoute('driving'), walking: noRoute('walking') }
      : { driving: unsafeDrive, walking: noRoute('walking') }) as RouteOptions
    const route = options.driving
    return {
      incident: ref({ incident_id: 'incident_replay', scenario_id: historicalScenario.scenario_id, status: 'active', forecast_id: manifest.forecast_id }),
      scenario: ref(historicalScenario), forecast: shallowRef({ manifest, layers: [] }), offset: ref(0),
      routeDeparture: ref('2020-04-05T09:00:00Z'), routeOrigin: ref(), verifiedAt: ref('2020-04-05T09:00:05Z'),
      origins: computed(() => historicalScenario.demonstration_start_positions),
      start: ref('start_node_101'), departure: ref('2020-04-05T09:00:00'), destination: ref(''), destinations: computed(() => []),
      currentScenario: computed(() => false), syntheticScenario: computed(() => false), manualPosition: ref(),
      locating: ref(false), locationError: ref(''), canLocate: false, point: computed(() => undefined),
      route: computed(() => route), loading: ref(false), routing: ref(false), loadError: ref(''), routeError: ref(''),
      state: computed(() => refusal ? 'no_route' : 'route_available'),
      action: shallowRef({ forecastReady: true, connected: true, stale: false, officialInstruction: null, route }),
      dispatch, refresh: vi.fn(), calculate: vi.fn(), confirmManual: vi.fn(),
      routeOptions: shallowRef(options), travelMode: ref('driving'), selectTravelMode: vi.fn(),
    }
  },
}))
vi.mock('../map/ForecastMap.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return { __esModule: true, default: defineComponent({ render: () => h('div') }) }
})

const wrappers: { unmount(): void }[] = []
afterEach(() => { for (const wrapper of wrappers.splice(0)) wrapper.unmount(); dispatch.mockClear() })

async function mountCitizen() {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true }
  const router = createAppRouter(createMemoryHistory())
  router.push('/citizen?incident_id=incident_replay')
  await router.isReady()
  const wrapper = mount(CitizenView, { global: { plugins: [router] }, attachTo: document.body })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

it('keeps an unsafe route visible in Steps but never starts it', async () => {
  scene.kind = 'unsafe'
  const wrapper = await mountCitizen()
  const card = wrapper.get('.route-card')
  expect(card.get('.route-verification').text()).toBe('Unverified destination')
  expect(card.text()).toContain('Estimated arrival 09:11 UTC')
  await card.get('button.route-cta').trigger('click')
  await flushPromises()

  expect(wrapper.get('h1').text()).toBe('Route guidance')
  const risk = wrapper.get('.route-risk')
  expect(risk.attributes('data-risk')).toBe('unsafe')
  expect(risk.text()).toContain('Unsafe')
  expect(risk.text()).toContain('The destination may be reached by the modeled fire.')
  const start = wrapper.get('button.route-cta')
  expect(start.attributes('disabled')).toBeDefined()
  expect(wrapper.get('#route-blocked').text()).toContain('Not recommended: the destination may be reached by the modeled fire.')
  await start.trigger('click')
  expect(dispatch).not.toHaveBeenCalledWith({ type: 'evacuation_started' })
  expect(wrapper.findAll('button').filter((button) => button.text() === 'Confirm arrival')).toHaveLength(0)
})

it('names a reason shared by both modes once in the refusal', async () => {
  scene.kind = 'refusal'
  const wrapper = await mountCitizen()
  const refusal = wrapper.get('.calm-refusal')
  const shared = 'Road access and fire restrictions rule out a route.'
  expect(refusal.text().split(shared)).toHaveLength(2)
  expect(refusal.findAll('.calm-modes small')).toHaveLength(0)
  expect(refusal.findAll('.calm-modes button').map((button) => button.text())).toEqual(['Car · No route', 'Walk · No route'])
})
