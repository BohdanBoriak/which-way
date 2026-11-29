import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref, shallowRef } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import { historicalScenario } from '../operator/__fixtures__/historicalScenario'
import { createAppRouter } from '../router'
import CitizenView from './CitizenView.vue'

const calculate = vi.hoisted(() => vi.fn())
const manifest = { ...JSON.parse(manifestFixture), scenario_type: 'historical' }

// A historical replay whose forecast is ready but no starting point has been chosen yet.
vi.mock('./useCitizen', () => ({
  useCitizen: () => {
    const start = ref('')
    const manualPosition = ref()
    return {
      incident: ref({ incident_id: 'incident_replay', scenario_id: historicalScenario.scenario_id, status: 'active', forecast_id: manifest.forecast_id }),
      scenario: ref(historicalScenario), forecast: shallowRef({ manifest, layers: [] }), offset: ref(0),
      routeDeparture: ref(''), routeOrigin: ref(), verifiedAt: ref(''), origins: computed(() => historicalScenario.demonstration_start_positions),
      start, departure: ref('2020-04-05T09:00:00'), destination: ref(''), destinations: computed(() => []),
      currentScenario: computed(() => false), syntheticScenario: computed(() => false), manualPosition,
      locating: ref(false), locationError: ref(''), canLocate: false,
      point: computed(() => historicalScenario.demonstration_start_positions.find(({ id }) => id === start.value)?.position),
      route: computed(() => undefined), loading: ref(false), routing: ref(false), loadError: ref(''), routeError: ref(''),
      state: computed(() => 'location_required'),
      action: shallowRef({ forecastReady: true, connected: true, stale: false, officialInstruction: null, demoAlert: false }),
      dispatch: vi.fn(), refresh: vi.fn(), calculate, confirmManual: vi.fn(),
    }
  },
}))
vi.mock('maplibre-gl', () => {
  class MapLibreMap {
    touchZoomRotate = { disableRotation() {} }
    addControl() {}
    on() {}
    remove() {}
  }
  class NavigationControl {}
  return { MapLibreMap, NavigationControl, setWorkerUrl: () => {} }
})
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}))

const wrappers: { unmount(): void }[] = []
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  calculate.mockReset()
})

it('never treats "Find driving route" as a silent no-op before a start is chosen', async () => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false }
  const router = createAppRouter(createMemoryHistory())
  router.push('/citizen?incident_id=incident_replay')
  await router.isReady()
  const wrapper = mount(CitizenView, { global: { plugins: [router] }, attachTo: document.body })
  wrappers.push(wrapper)
  await flushPromises()

  const find = wrapper.findAll('button').filter((button) => button.text() === 'Find driving route')
  const main = find.find((button) => !button.element.closest('dialog'))!
  expect(main.attributes('disabled')).toBeUndefined()
  await main.trigger('click')
  await flushPromises()

  expect(calculate).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('Choose a starting point first: pick it on the map or in Route options.')
  expect((wrapper.get('dialog select').element.closest('dialog') as HTMLDialogElement).open).toBe(true)
  expect(wrapper.get('dialog select').findAll('option').map((option) => option.text()).slice(1)).toEqual([
    'Village road junction · demonstration start point', 'Forest road crossing · demonstration start point',
  ])

  // Once a start is chosen the same button requests the route.
  await wrapper.get('dialog select').setValue('start_node_101')
  await main.trigger('click')
  expect(calculate).toHaveBeenCalledTimes(1)
})
