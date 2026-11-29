import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref, shallowRef } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import type { RouteOptions, RouteResult } from '../api/types'
import { historicalScenario } from '../operator/__fixtures__/historicalScenario'
import { createAppRouter } from '../router'
import CitizenView from './CitizenView.vue'

// Local fixtures for walking contract v0.5: a walk to a safe point with a route summary, and a car route.
const manifest = { ...JSON.parse(manifestFixture), scenario_type: 'historical' }
const end: [number, number] = [29.95, 51.2]
const walkToSafePoint: RouteResult = {
  forecast_id: manifest.forecast_id, travel_mode: 'walking', status: 'route_found', warnings: [],
  risk: { level: 'safe', reasons: [{ code: 'safe_point_destination', severity: 'info',
    message: 'Destination is a safe point outside the modeled fire, not a named place.' }] },
  geometry: { type: 'LineString', coordinates: [[30.0512, 51.3871], end] },
  destination: { destination_id: 'safe_point_4821', name: 'Safe point · 1.4 km from the fire', source: 'osm_roads',
    provenance: 'observed', verification_status: 'unverified', kind: 'safe_point', position: { type: 'Point', coordinates: end } },
  distance_m: 3600, duration_s: 3000, estimated_arrival_time: '2020-04-05T09:50:00Z',
  route_summary: {
    road_types: [{ type: 'unpaved_road', distance_m: 800 }, { type: 'paved_road', distance_m: 2300 }, { type: 'path', distance_m: 500 }],
    min_distance_to_fire_m: 1200, destination_distance_to_fire_m: 1400,
  },
}
const car: RouteResult = { ...walkToSafePoint, travel_mode: 'driving', risk: { level: 'caution', reasons: [
  { code: 'destination_unknown_coverage', severity: 'caution', message: 'Coverage unknown.' }] },
destination: historicalScenario.evacuation_points[0]!, route_summary: undefined }
const map = vi.hoisted(() => ({ destination: undefined as { name: string } | undefined }))

vi.mock('./useCitizen', () => ({
  useCitizen: () => {
    const options = { driving: car, walking: walkToSafePoint } as RouteOptions
    return {
      incident: ref({ incident_id: 'incident_replay', scenario_id: historicalScenario.scenario_id, status: 'active', forecast_id: manifest.forecast_id }),
      scenario: ref(historicalScenario), forecast: shallowRef({ manifest, layers: [] }), offset: ref(0),
      routeDeparture: ref('2020-04-05T09:00:00Z'), routeOrigin: ref(), verifiedAt: ref('2020-04-05T09:00:05Z'),
      origins: computed(() => historicalScenario.demonstration_start_positions),
      start: ref('start_node_101'), departure: ref('2020-04-05T09:00:00'), destination: ref(''), destinations: computed(() => []),
      currentScenario: computed(() => false), syntheticScenario: computed(() => false), manualPosition: ref(),
      locating: ref(false), locationError: ref(''), canLocate: false, point: computed(() => undefined),
      route: computed(() => walkToSafePoint), loading: ref(false), routing: ref(false), loadError: ref(''), routeError: ref(''),
      state: computed(() => 'route_available'),
      action: shallowRef({ forecastReady: true, connected: true, stale: false, officialInstruction: null, route: walkToSafePoint }),
      dispatch: vi.fn(), refresh: vi.fn(), calculate: vi.fn(), confirmManual: vi.fn(),
      routeOptions: shallowRef(options), travelMode: ref('walking'), selectTravelMode: vi.fn(),
    }
  },
}))
vi.mock('../map/ForecastMap.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    __esModule: true,
    default: defineComponent({
      props: ['destination'],
      setup(props) { return () => { map.destination = props.destination; return h('div') } },
    }),
  }
})

const wrappers: { unmount(): void }[] = []
afterEach(() => { for (const wrapper of wrappers.splice(0)) wrapper.unmount() })

it('labels a safe point by its distance from the fire and keeps fire distances in Details', async () => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true }
  const router = createAppRouter(createMemoryHistory())
  router.push('/citizen?incident_id=incident_replay')
  await router.isReady()
  const wrapper = mount(CitizenView, { global: { plugins: [router] }, attachTo: document.body })
  wrappers.push(wrapper)
  await flushPromises()

  const card = wrapper.get('.route-card')
  expect(card.get('h1').text()).toBe('Safe point · 1.4 km from the fire')
  expect(card.get('.route-verification').text()).toBe('Safe point · unverified')
  expect(card.text()).toContain('Estimated arrival 09:50 UTC')
  expect(card.text()).toContain('No modeled fire')
  expect(card.text()).not.toMatch(/Safe(?! point)/)
  expect(card.get('.route-roads').text()).toBe('2.3 km road · 0.8 km track · 0.5 km path')
  expect(card.text()).not.toContain('Closest to fire')
  await vi.waitFor(() => expect(map.destination?.name).toBe('Safe point · 1.4 km from the fire'))

  const details = wrapper.get('dialog')
  expect(details.text()).toContain('Destination · Safe point · 1.4 km from the fire')
  expect(details.text()).toContain('Closest to fire: 1.2 km')
  expect(details.text()).toContain('Destination 1.4 km from the fire')
  expect(details.text()).toContain('Roads on the route · 2.3 km road · 0.8 km track · 0.5 km path')
})
