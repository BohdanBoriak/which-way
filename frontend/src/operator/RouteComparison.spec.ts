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
  expect(walking.get('.deadline-mode').text()).toContain('Deadlines are for driving only.')
})
