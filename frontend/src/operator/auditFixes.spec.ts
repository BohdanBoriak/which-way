import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import type { ForecastData } from '../map/artifacts'
import ForecastDetails from '../map/ForecastDetails.vue'
import DeadlinePanel from './DeadlinePanel.vue'
import RouteComparison from './RouteComparison.vue'
import { deadlineNodeLabels } from './deadlineNodes'
import { shortScenarioLabel } from './scenarioLabel'
import { historicalForecast, historicalScenario } from './__fixtures__/historicalScenario'

vi.mock('../api/operations', () => ({ api: { route: vi.fn(), compareRoutes: vi.fn() } }))

const wrappers: { unmount(): void }[] = []
afterEach(() => { for (const wrapper of wrappers.splice(0)) wrapper.unmount() })

const time = '2020-04-06T14:30:00Z'
const node = (node_id: string, coordinates: [number, number]) => ({
  type: 'Feature' as const, geometry: { type: 'Point' as const, coordinates },
  properties: { forecast_id: 'forecast_hist_01', node_id, provenance: 'modeled' as const, status: 'deadline_known' as const,
    latest_departure_time: '2020-04-06T15:00:00Z' },
})
// 0.0108 degrees of latitude is about 1.2 km.
const nearJunction = node('osm_1234567890', [30.0512, 51.3979])
const farAway = node('osm_42', [31.5, 52.5])
const forecast = {
  ...historicalForecast,
  layers: [...historicalForecast.layers, {
    type: 'FeatureCollection', role: 'evacuation_deadlines', forecast_id: 'forecast_hist_01', features: [nearJunction, farAway],
  }],
} as unknown as ForecastData

it('names deadline nodes after the nearest known place, else by number', () => {
  const labels = deadlineNodeLabels([nearJunction, farAway], [{ name: 'Village road junction', coordinates: [30.0512, 51.3871] }])
  expect(labels.get('osm_1234567890')).toBe('Node near Village road junction · 1.2 km')
  expect(labels.get('osm_42')).toBe('Road node #2')
})

it('shows readable deadline node labels with the raw ID as a tooltip', async () => {
  const wrapper = mount(DeadlinePanel, { props: { forecast, scenario: historicalScenario, time, error: '', modelValue: 'osm_1234567890' } })
  wrappers.push(wrapper)
  const options = wrapper.findAll('option').slice(1)
  expect(options.map((option) => option.text())).toEqual(['Node near Village road junction · 1.2 km', 'Road node #2'])
  expect(options.map((option) => option.attributes('value'))).toEqual(['osm_1234567890', 'osm_42'])
  expect(options[0]!.attributes('title')).toBe('osm_1234567890')
  expect(wrapper.get('.metadata dd').text()).toContain('Node near Village road junction · 1.2 km')
  expect(wrapper.get('.metadata dd').attributes('title')).toBe('osm_1234567890')
})

it('tells walkers that walking departure limits are unavailable', () => {
  const wrapper = mount(DeadlinePanel, { props: { forecast, time, error: '', modelValue: '', travelMode: 'walking' } })
  wrappers.push(wrapper)
  expect(wrapper.get('.deadline-mode').text()).toBe('Driving deadlines only. Walking departure limits are unavailable.')
  expect(wrapper.text()).not.toContain('leave earlier')
})

it('explains that custom origins attach to the nearest road node', async () => {
  const wrapper = mount(RouteComparison, { props: { forecast: historicalForecast, scenario: historicalScenario } })
  wrappers.push(wrapper)
  await wrapper.get('select').setValue('custom')
  const hint = wrapper.get('small').text()
  expect(hint).toContain('nearest usable road node')
  expect(hint).toContain('1.5 km')
  expect(hint).not.toContain('exactly')
})

it('explains a frame without a hazard polygon', () => {
  const wrapper = mount(ForecastDetails, { props: { data: historicalForecast, modelValue: 123 } })
  wrappers.push(wrapper)
  const note = wrapper.get('[role=status]').text()
  expect(note).toContain('No hazard polygon is published for the selected frame.')
  expect(note).toContain('Road Clock')
})

it('shortens long scenario names for the header', () => {
  expect(shortScenarioLabel('Chornobyl exclusion zone wildfire, 23 April 2020 (Copernicus EMSR435)')).toBe('Chornobyl 2020 · EMSR435')
  expect(shortScenarioLabel('Synthetic forest-fire exercise')).toBe('Synthetic forest-fire…')
  expect(shortScenarioLabel('Short name')).toBe('Short name')
})
