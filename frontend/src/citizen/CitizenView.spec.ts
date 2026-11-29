import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import apiFixtures from '../../../contracts/examples/api.json?raw'
import App from '../App.vue'
import { historicalScenario } from '../operator/__fixtures__/historicalScenario'
import { createAppRouter } from '../router'

const { cases } = JSON.parse(apiFixtures)
const synthetic = cases.scenario_detail.response
const incident = { ...cases.incident_created.response, incident_id: 'incident_live_01' }
const mounted: { unmount(): void }[] = []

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

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount()
  vi.unstubAllGlobals()
})

async function citizen(detail: object) {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (path === '/api/health') return Response.json({ status: 'ok' })
    if (path === `/api/scenarios/${synthetic.scenario_id}`) return Response.json(detail)
    if (path === `/api/incidents/${incident.incident_id}`) return Response.json(incident)
    return Response.json({ error: { code: 'not_found', message: 'Not found.' } }, { status: 404 })
  }))
  const router = createAppRouter(createMemoryHistory())
  router.push(`/citizen?incident_id=${incident.incident_id}`)
  await router.isReady()
  const wrapper = mount(App, { global: { plugins: [router] } })
  mounted.push(wrapper)
  await vi.waitFor(() => expect(wrapper.find('h1').exists()).toBe(true), { timeout: 5000 })
  await flushPromises()
  return wrapper
}

it('labels a historical incident with its observed sources and collapsed limitations', async () => {
  const wrapper = await citizen({ ...historicalScenario, scenario_id: synthetic.scenario_id })
  expect(wrapper.text()).toContain('Historical replay')
  const provenance = wrapper.get('.calm-provenance')
  expect(provenance.attributes('open')).toBeUndefined()
  expect(provenance.text()).toContain('Historical scenario')
  expect(provenance.text()).toContain('Copernicus EMS Rapid Mapping EMSR435')
  expect(wrapper.text()).not.toContain('Training scenario')
})

it('offers a real 112 link in Menu without a call simulation', async () => {
  const wrapper = await citizen(synthetic)
  await wrapper.get('.project-menu__trigger').trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('Simulate calling 112')
  expect(wrapper.get('.project-menu a[href="tel:112"]').text()).toBe('Call 112 in Ukraine')
  expect(wrapper.get('.project-menu').text()).toContain('Follow official instructions.')
  expect(wrapper.get('.project-menu').text()).toContain('Call 112 only in a real emergency.')
})
