import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ForecastForm from './ForecastForm.vue'
import RouteComparison from './RouteComparison.vue'
import ScenarioDetails from './ScenarioDetails.vue'
import { historicalForecast, historicalScenario } from './__fixtures__/historicalScenario'

const services = vi.hoisted(() => ({ route: vi.fn(), compareRoutes: vi.fn() }))
vi.mock('../api/operations', () => ({ api: services }))

const wrappers: { unmount(): void }[] = []
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  vi.resetAllMocks()
})
function keep<T extends { unmount(): void }>(wrapper: T) {
  wrappers.push(wrapper)
  return wrapper
}

it('offers only catalog observations and prefills the reference time from availability', async () => {
  const wrapper = keep(mount(ForecastForm, { props: { scenario: historicalScenario, disabled: false } }))
  const [observation, windowSelect] = wrapper.findAll('select')
  expect(observation!.findAll('option').map((option) => option.attributes('value'))).toEqual(['0', '1'])
  expect(observation!.text()).not.toContain('Synthetic ignition')
  expect(wrapper.find('input[type="checkbox"]').exists()).toBe(false)
  const reference = wrapper.get('input[type="datetime-local"]')
  expect((reference.element as HTMLInputElement).value).toMatch(/^2020-04-06T14:30(:00)?$/)
  await observation!.setValue('1')
  expect((reference.element as HTMLInputElement).value).toMatch(/^2020-04-08T20:05(:00)?$/)

  await windowSelect!.setValue('21600/1800')
  await wrapper.get('form').trigger('submit')
  expect(wrapper.emitted('start')![0]![0]).toEqual({
    initial_observation: { kind: 'catalog_observation', source_id: 'copernicus_ems_emsr435', observation_id: 'emsr435_aoi02_delineation' },
    forecast_reference_time: '2020-04-08T20:05:00Z', forecast_horizon_s: 21600, forecast_step_s: 1800,
  })

  await reference.setValue('2020-04-08T09:00:00')
  await wrapper.get('form').trigger('submit')
  expect(wrapper.get('[role="alert"]').text()).toContain('at or after observation and input availability')
  expect(wrapper.emitted('start')).toHaveLength(1)
})

it('rejects a custom step that does not divide the horizon', async () => {
  const wrapper = keep(mount(ForecastForm, { props: { scenario: historicalScenario, disabled: false } }))
  await wrapper.findAll('select')[1]!.setValue('custom')
  const [horizon, step] = wrapper.findAll('input[type="number"]')
  await horizon!.setValue(3600)
  await step!.setValue(1000)
  await wrapper.get('form').trigger('submit')
  expect(wrapper.get('[role="alert"]').text()).toContain('step must divide the horizon')
})

it('routes from a scenario start node with an optional destination and shows unverified warnings', async () => {
  const destination = historicalScenario.evacuation_points[0]!
  services.route.mockImplementation(async (request) => ({
    forecast_id: request.forecast_id, status: 'route_found', warnings: ['The destination is not officially verified.'],
    geometry: { type: 'LineString', coordinates: [request.origin.coordinates, destination.position.coordinates] },
    destination, distance_m: 52000, duration_s: 3000,
    estimated_arrival_time: new Date(Date.parse(request.departure_time) + 3000000).toISOString().replace('.000Z', 'Z'),
  }))
  const wrapper = keep(mount(RouteComparison, { props: { forecast: historicalForecast, scenario: historicalScenario } }))
  const [start, target] = wrapper.findAll('select')
  expect(start!.findAll('option').map((option) => option.text())).toEqual([
    'Village road junction · demonstration start point', 'Forest road crossing · demonstration start point', 'Custom coordinates',
  ])
  expect(target!.findAll('option').map((option) => option.text())).toEqual([
    'Let the backend choose', 'Ivankiv town centre · unverified', 'Chornobyl town · unverified',
  ])
  await start!.setValue('start_node_202')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  const request = services.route.mock.calls[0]![0]
  expect(request.origin.coordinates).toEqual([29.9123, 51.4255])
  expect(request).not.toHaveProperty('destination_id')
  expect(request.departure_time).toBe('2020-04-06T14:30:00Z')
  expect(wrapper.text()).toContain('Ivankiv town centre · unverified')
  expect(wrapper.text()).toContain('The destination is not officially verified.')
})

it('labels a historical scenario with its sources, model and collapsed limitations', () => {
  const wrapper = keep(mount(ScenarioDetails, { props: { scenario: historicalScenario, manifest: historicalForecast.manifest } }))
  expect(wrapper.text()).toContain('Historical scenario')
  expect(wrapper.text()).toContain('observed data')
  expect(wrapper.text()).toContain('pyretechnics 2025.1')
  expect(wrapper.get('a[href^="https://emergency.copernicus.eu"]').text()).toContain('EMSR435')
  const limitations = wrapper.get('.provenance-limitations')
  expect(limitations.attributes('open')).toBeUndefined()
  expect(limitations.text()).toContain('Limitations (2)')
})
