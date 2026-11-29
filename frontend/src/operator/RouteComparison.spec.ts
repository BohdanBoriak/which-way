import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import DeadlinePanel from './DeadlinePanel.vue'
import RouteComparison from './RouteComparison.vue'
import { historicalForecast, historicalScenario } from './__fixtures__/historicalScenario'

const routes = vi.hoisted(() => ({ route: vi.fn(), compareRoutes: vi.fn() }))
vi.mock('../api/operations', () => ({ api: routes }))

const departure = '2020-04-06T14:30:00Z'
const ivankiv = historicalScenario.evacuation_points[0]!
const walkingWarning = 'Walking times assume 1.2 m/s on mapped paths and roads; terrain, smoke, crowding and fitness are not modeled.'
const found = (travel_mode: string) => ({
  forecast_id: 'forecast_hist_01', travel_mode, status: 'route_found',
  warnings: ['WHICH WAY is an experimental decision-support prototype.', ...(travel_mode === 'walking' ? [walkingWarning] : [])],
  risk: { level: 'safe', reasons: [{ code: 'outside_modeled_spread', severity: 'info', message: 'Destination outside the modeled spread.' }] },
  geometry: { type: 'LineString', coordinates: [[30.0512, 51.3871], [29.8912, 50.9365]] },
  destination: ivankiv, distance_m: 2400, duration_s: 1830, estimated_arrival_time: '2020-04-06T15:00:30Z',
})
const wrappers: { unmount(): void }[] = []

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  vi.resetAllMocks()
})

function comparison() {
  const wrapper = mount(RouteComparison, { props: { forecast: historicalForecast, scenario: historicalScenario } })
  wrappers.push(wrapper)
  return wrapper
}

async function compare(wrapper: ReturnType<typeof comparison>, mode?: 'Car' | 'Walk') {
  if (mode) await wrapper.findAll('.mode-switch input').at(mode === 'Car' ? 0 : 1)!.setValue(true)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
}

it('sends the selected travel mode and labels walking results as estimates', async () => {
  routes.route.mockImplementation(async (body: { travel_mode: string }) => found(body.travel_mode))
  const wrapper = comparison()
  expect(wrapper.get('.mode-switch').text()).toContain('Car')
  await compare(wrapper)
  expect(routes.route.mock.calls[0]![0]).toMatchObject({ travel_mode: 'driving', departure_time: departure })
  expect(wrapper.get('.route-result h3').text()).toContain('Car')
  expect(wrapper.text()).toContain('30 min 30 s')
  expect(wrapper.find('.walking-note').exists()).toBe(false)

  await compare(wrapper, 'Walk')
  expect(routes.route.mock.calls[1]![0]).toMatchObject({ travel_mode: 'walking', departure_time: departure })
  expect(wrapper.emitted('update:travelMode')).toEqual([['walking']])
  expect(wrapper.text()).toContain('Walking · forecast')
  expect(wrapper.get('.route-result h3').text()).toContain('Walk')
  expect(wrapper.text()).toContain('about 31 min on foot (estimate)')
  expect(wrapper.get('details .walking-note').text()).toBe(walkingWarning)
  expect(wrapper.emitted('route')!.at(-1)).toEqual([expect.objectContaining({ route: expect.any(Object) }), departure, 'walking'])
})

it('shows mode_not_supported as a clear message', async () => {
  routes.route.mockResolvedValue({
    forecast_id: 'forecast_hist_01', travel_mode: 'walking', status: 'insufficient_data', warnings: [],
    reason: 'Walking routes are not available for this scenario\'s road data (mode_not_supported).',
    risk: { level: 'caution', reasons: [{ code: 'mode_not_supported', severity: 'caution', message: 'Walking routes are not available (mode_not_supported).' }] },
  })
  const wrapper = comparison()
  await compare(wrapper, 'Walk')
  expect(wrapper.get('.mode-unsupported').text()).toBe(
    'Walking routes are not available for this scenario: its road data has no mapped footpaths. Switch to Car.')
  expect(wrapper.find('button[type="button"]').exists()).toBe(false)
})

it('rejects a response for a different travel mode', async () => {
  routes.route.mockResolvedValue(found('driving'))
  const wrapper = comparison()
  await compare(wrapper, 'Walk')
  expect(wrapper.find('.route-result').exists()).toBe(false)
  expect(wrapper.text()).toContain('The route response is for a different travel mode.')
  expect(wrapper.emitted('route')!.every(([result]) => result === undefined)).toBe(true)
})

it('labels deadlines as driving-only when walking is selected', () => {
  const props = { forecast: historicalForecast, time: departure, error: '', modelValue: '' }
  const driving = mount(DeadlinePanel, { props })
  const walking = mount(DeadlinePanel, { props: { ...props, travelMode: 'walking' as const } })
  wrappers.push(driving, walking)
  expect(driving.get('h2').text()).toBe('Evacuation Deadline Map')
  expect(driving.find('.deadline-mode').exists()).toBe(false)
  expect(walking.get('h2').text()).toBe('Driving deadlines')
  expect(walking.get('section').attributes('aria-label')).toBe('Driving deadlines')
  expect(walking.get('.deadline-mode').text()).toBe('Driving deadlines only. Walking departure limits are unavailable.')
})

// Walking contract v0.5 fixtures: route summary, safe point destination and per-variant comparison distance.
const summary = {
  road_types: [{ type: 'path', distance_m: 500 }, { type: 'paved_road', distance_m: 1900 }],
  min_distance_to_fire_m: 1200, destination_distance_to_fire_m: 3100,
}
const end = [29.8912, 50.9365] as [number, number]
const safePoint = { destination_id: 'safe_point_4821', name: 'Safe point · 3.1 km from the fire', source: 'osm_roads',
  provenance: 'observed', verification_status: 'unverified', kind: 'safe_point', position: { type: 'Point', coordinates: end } }

it('shows road types and distances to the fire for a found route', async () => {
  routes.route.mockResolvedValue({ ...found('driving'), route_summary: summary })
  const wrapper = comparison()
  await compare(wrapper)
  expect(wrapper.get('.route-roads').text()).toBe('1.9 km road · 0.5 km path')
  expect(wrapper.get('.route-fire-distance').text()).toBe('Closest to fire: 1.2 km · Destination 3.1 km from the fire')
})

it('accepts a walking safe point at the route end and rejects one elsewhere', async () => {
  routes.route.mockResolvedValue({ ...found('walking'), destination: safePoint, route_summary: summary })
  const wrapper = comparison()
  await compare(wrapper, 'Walk')
  expect(wrapper.find('.route-result').exists()).toBe(true)
  expect(wrapper.text()).toContain('Safe point · 3.1 km from the fire')

  routes.route.mockResolvedValue({ ...found('walking'), destination: { ...safePoint, position: { type: 'Point', coordinates: [29.9, 50.9] } } })
  await compare(wrapper)
  expect(wrapper.find('.route-result').exists()).toBe(false)
  expect(wrapper.text()).toContain('destination could not be verified')

  // Real road data cannot produce a synthetic safe point.
  routes.route.mockResolvedValue({ ...found('walking'), destination: { ...safePoint, provenance: 'synthetic', verification_status: 'demonstration' } })
  await compare(wrapper)
  expect(wrapper.find('.route-result').exists()).toBe(false)
  expect(wrapper.text()).toContain('destination could not be verified')
})

it('shows each comparison variant distance when distance_m is present', async () => {
  routes.compareRoutes.mockImplementation(async () => ({
    route: found('driving'),
    explanation: { comparisons: [
      { strategy: 'fastest', outcome: 'route_found', distance_m: 1850, duration_s: 900 },
      { strategy: 'static', outcome: 'no_route', distance_m: 2050 },
      { strategy: 'adaptive', outcome: 'route_found', distance_m: 2400, duration_s: 1830 },
    ] },
  }))
  const forecast = { ...historicalForecast, manifest: { ...historicalForecast.manifest, schema_version: '1.1' } } as typeof historicalForecast
  const wrapper = mount(RouteComparison, { props: { forecast, scenario: historicalScenario } })
  wrappers.push(wrapper)
  await compare(wrapper)
  const distances = wrapper.findAll('article.route-result').map((article) => article.findAll('dt')
    .find((term) => term.text() === 'Distance')?.element.nextElementSibling?.textContent)
  expect(distances).toEqual(['1.9 km', '2.0 km', '2.4 km'])
})
