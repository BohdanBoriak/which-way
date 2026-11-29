import { flushPromises, mount } from '@vue/test-utils'
import { computed, ref, shallowRef } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import type { Point, RouteResult } from '../api/types'
import { historicalScenario } from '../operator/__fixtures__/historicalScenario'
import { createAppRouter } from '../router'
import CitizenView from './CitizenView.vue'

const calculate = vi.hoisted(() => vi.fn())
const example = vi.hoisted(() => ({ liveRefusal: false }))
const manifest = { ...JSON.parse(manifestFixture), scenario_type: 'historical' }
const warning = 'Start attached to the nearest road node 322 m away.'
const denial: RouteResult = {
  status: 'no_route', forecast_id: manifest.forecast_id, warnings: [warning],
  reason: 'The known directed access and hazard restrictions rule out a route to the eligible destinations.',
  risk: {
    level: 'unsafe',
    reasons: [{ code: 'no_route', message: 'The known directed access and hazard restrictions rule out a route to the eligible destinations.', severity: 'unsafe' }],
  },
}

// A historical replay whose forecast is ready but no starting point has been chosen yet.
vi.mock('./useCitizen', () => ({
  useCitizen: () => {
    const start = ref('')
    const live = example.liveRefusal
    const manualPosition = ref<Point | undefined>(live ? { type: 'Point', coordinates: [24, 49] } : undefined)
    return {
      incident: ref({ incident_id: 'incident_replay', scenario_id: historicalScenario.scenario_id, status: 'active', forecast_id: manifest.forecast_id }),
      scenario: ref(live ? { ...historicalScenario, scenario_type: 'current' } : historicalScenario),
      forecast: shallowRef({ manifest, layers: [] }), offset: ref(0),
      routeDeparture: ref(''), routeOrigin: ref(), verifiedAt: ref(''), origins: computed(() => historicalScenario.demonstration_start_positions),
      start, departure: ref('2020-04-05T09:00:00'), destination: ref(''), destinations: computed(() => []),
      currentScenario: computed(() => live), syntheticScenario: computed(() => false), manualPosition,
      locating: ref(false), locationError: ref(''), canLocate: live,
      point: computed(() => historicalScenario.demonstration_start_positions.find(({ id }) => id === start.value)?.position),
      route: computed(() => live ? denial : undefined), loading: ref(false), routing: ref(false), loadError: ref(''), routeError: ref(''),
      state: computed(() => live ? 'no_route' : 'location_required'),
      action: shallowRef({ forecastReady: true, connected: true, stale: false, officialInstruction: null }),
      dispatch: vi.fn(), refresh: vi.fn(), calculate, confirmManual: vi.fn(),
      routeOptions: shallowRef(), travelMode: ref('driving'), selectTravelMode: vi.fn(),
    }
  },
}))
vi.mock('../map/ForecastMap.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    __esModule: true,
    default: defineComponent({
      emits: ['ready'],
      mounted() { this.$emit('ready') },
      render() { return h('div') },
    }),
  }
})

const wrappers: { unmount(): void }[] = []
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  calculate.mockReset()
  example.liveRefusal = false
})

async function mountCitizen() {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false }
  const router = createAppRouter(createMemoryHistory())
  router.push('/citizen?incident_id=incident_replay')
  await router.isReady()
  const wrapper = mount(CitizenView, { global: { plugins: [router] }, attachTo: document.body })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

it('never treats "Find route" as a silent no-op before a start is chosen', async () => {
  const wrapper = await mountCitizen()
  const find = wrapper.findAll('button').filter((button) => button.text() === 'Find route')
  const main = find.find((button) => !button.element.closest('dialog'))!
  expect(main.attributes('disabled')).toBeUndefined()
  await main.trigger('click')
  await flushPromises()

  expect(calculate).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('Choose a starting point first: pick it on the map or in Route options.')
  expect((wrapper.get('dialog select').element.closest('dialog') as HTMLDialogElement).open).toBe(true)
  expect(wrapper.get('dialog select').findAll('option').map((option) => option.text()).slice(1)).toEqual([
    'Village road junction · example start point', 'Forest road crossing · example start point',
  ])

  // Once a start is chosen the same button requests the route.
  await wrapper.get('dialog select').setValue('start_node_101')
  await main.trigger('click')
  expect(calculate).toHaveBeenCalledTimes(1)
})

it('keeps one recovery action and moves long no-route warnings into collapsed details', async () => {
  example.liveRefusal = true
  const wrapper = await mountCitizen()
  await vi.waitFor(() => {
    expect(wrapper.get('button.calm-primary').text()).toBe('Choose another start on map')
  })

  expect(wrapper.get('h1').text()).toBe('No driving route found')
  const refusal = wrapper.get('.calm-refusal')
  expect(refusal.text()).toContain('Road access and fire restrictions rule out a route.')
  expect(refusal.text()).toContain('Follow official instructions from emergency services.')
  expect(refusal.text()).not.toContain(warning)
  expect(wrapper.findAll('button.calm-primary')).toHaveLength(1)

  await wrapper.get('.calm-text-button').trigger('click')
  const dialog = wrapper.get('dialog[open]')
  const assessment = dialog.get('details')
  expect(assessment.attributes('open')).toBeUndefined()
  expect(assessment.text()).toContain(denial.reason)
  expect(assessment.text()).toContain(warning)
  await vi.waitFor(() => expect(dialog.text()).toContain('Published forecast'))
  expect(dialog.findAll('summary').filter((summary) => summary.text().startsWith('Sources'))).toHaveLength(1)
})
