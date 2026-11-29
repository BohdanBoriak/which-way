import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import apiFixtures from '../../../contracts/examples/api.json?raw'
import App from '../App.vue'
import { createAppRouter } from './index'

const { cases } = JSON.parse(apiFixtures)
const scenario = cases.scenario_detail.response
const incident = { ...cases.incident_created.response, incident_id: 'incident_live_01' }
const mounted: Array<{ unmount: () => void }> = []

// jsdom has no WebGL, so MapLibre is replaced with a minimal test double.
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

async function renderAt(path: string) {
  const router = createAppRouter(createMemoryHistory())
  router.push(path)
  await router.isReady()
  const wrapper = mount(App, { global: { plugins: [router] } })
  mounted.push(wrapper)
  await vi.waitFor(() => expect(wrapper.find('h1').exists()).toBe(true), { timeout: 5000 })
  await flushPromises()
  return { wrapper, router }
}

function reply(path: string): Response {
  if (path === '/api/health') return Response.json({ status: 'ok' })
  if (path === '/api/scenarios') return Response.json(cases.scenario_list.response)
  if (path === `/api/scenarios/${scenario.scenario_id}`) return Response.json(scenario)
  if (path === '/api/incidents') return Response.json(incident, { status: 201 })
  if (path === `/api/incidents/${incident.incident_id}`) return Response.json(incident)
  return Response.json({ error: { code: 'incident_not_found', message: 'The requested incident was not found.' } }, { status: 404 })
}

describe('app routes', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(async (path: string, _options: RequestInit) => reply(path)))
  })
  afterEach(() => {
    for (const wrapper of mounted.splice(0)) wrapper.unmount()
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it('renders the Operator Dashboard at /operator', async () => {
    const { wrapper } = await renderAt('/operator')
    expect(wrapper.find('h1').text()).toBe('WHICH WAY / Operator')
    expect(wrapper.find('[aria-label="Operator map"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Backend online')
  })

  it('switches operator workspaces without leaving the dashboard', async () => {
    const { wrapper, router } = await renderAt('/operator')
    const hidden = (selector: string) => wrapper.get(selector).attributes('style')?.includes('display: none') ?? false
    const tabs = wrapper.get('[aria-label="Workspaces"]')
    const [mapButton, roadsButton] = tabs.findAll('button')
    expect(hidden('.operator-overview')).toBe(false)
    await roadsButton.trigger('click')
    expect(roadsButton.attributes('aria-pressed')).toBe('true')
    expect(hidden('.operator-timeline')).toBe(false)
    expect(hidden('.operator-overview')).toBe(true)
    await tabs.get('select').setValue('scenario')
    expect(wrapper.get('.operator-tools .panel').isVisible()).toBe(true)
    expect(hidden('.operator-timeline')).toBe(true)
    await mapButton.trigger('click')
    expect(hidden('.operator-overview')).toBe(false)
    expect(hidden('.operator-tools')).toBe(true)
    expect(router.currentRoute.value.fullPath).toBe('/operator')
  })

  it('renders the Citizen Interface at /citizen', async () => {
    const { wrapper } = await renderAt('/citizen')
    expect(wrapper.get('h1').text()).toBe('Your location')
    expect(wrapper.text()).toContain('Experimental decision-support prototype')
    expect(wrapper.text()).toContain('Emergency help')
    expect(wrapper.get('a[href="/operator"]').text()).toBe('Operator sign-in')
    expect(wrapper.get('a[href="/demo"]').text()).toBe('Demonstration')
  })

  it.each(['/', '/unknown'])('opens the public location screen from %s without fetching operator data', async (path) => {
    const { router, wrapper } = await renderAt(path)
    expect(router.currentRoute.value.path).toBe('/')
    expect(wrapper.get('h1').text()).toBe('Your location')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('takes the returned incident ID to Citizen Interface while the forecast is unpublished', async () => {
    const { wrapper, router } = await renderAt('/operator')
    expect(wrapper.text()).toContain('Synthetic scenario')
    expect(wrapper.text()).toContain('Initial observations')
    expect(wrapper.text()).toContain(scenario.initial_observations[0].observation_id)
    expect(wrapper.text()).toContain('Scenario area (WGS84)')
    expect(wrapper.text()).toContain(scenario.data_sources[0].dataset_reference)
    expect(wrapper.text()).not.toContain('Mock mode')
    await wrapper.findAll('button').find((button) => button.text() === 'Create incident')!.trigger('click')
    await flushPromises()
    expect(fetch).toHaveBeenCalledWith('/api/incidents', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ scenario_id: scenario.scenario_id }),
    }))
    expect(fetch).toHaveBeenCalledWith(`/api/incidents/${incident.incident_id}`, expect.objectContaining({ method: 'GET' }))
    expect(wrapper.text()).toContain('Incident created')
    expect(wrapper.findAll('button').find((button) => button.text() === 'Run forecast')!.attributes()).not.toHaveProperty('disabled')
    const href = wrapper.get('a[href^="/citizen"]').attributes('href')!
    expect(href).toBe(`/citizen?incident_id=${incident.incident_id}`)
    await router.push(href)
    await vi.waitFor(() => expect(wrapper.text()).toContain(incident.incident_id))
    await flushPromises()
    expect(wrapper.text()).toContain(incident.incident_id)
    expect(wrapper.text()).toContain('No forecast has been published yet.')
    expect(wrapper.text()).toContain(scenario.demonstration_start_positions[0].name)
    expect(wrapper.get('[data-action-state]').attributes('data-action-state')).toBe('forecast_unavailable')
    expect(wrapper.text()).not.toContain('Find driving route')
    expect(vi.mocked(fetch).mock.calls.map(([path]) => path)).not.toContain('/api/routes')
    expect(vi.mocked(fetch).mock.calls.map(([path]) => path)).not.toContain(`/api/incidents/${incident.incident_id}/forecasts`)
  })

  it('keeps emergency help available when the incident link is missing', async () => {
    const { wrapper } = await renderAt('/citizen')
    expect(wrapper.get('button[aria-haspopup="dialog"]').text()).toBe('Help')
    expect(wrapper.get('dialog').text()).toContain('Emergency help')
    expect(wrapper.get('dialog a[href="tel:112"]').text()).toContain('Call 112 in Ukraine')
  })

  it('does not expose the simulated alert route in live mode', async () => {
    const { router } = await renderAt('/demo/alert?incident_id=incident_demo_01')
    expect(router.currentRoute.value.fullPath).toBe('/')
    expect(router.hasRoute('demo-alert')).toBe(false)
  })

  it.each([
    ['/citizen?incident_id=', 'invalid incident ID'],
    ['/citizen?incident_id=bad%2Fid', 'invalid incident ID'],
    ['/citizen?incident_id=first&incident_id=second', 'invalid incident ID'],
  ])('rejects an incomplete or invalid link at %s without requesting an incident', async (path, message) => {
    const { wrapper } = await renderAt(path)
    expect(wrapper.get('[role="alert"]').text()).toContain(message)
    expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual(['/api/health'])
  })

  it('opens the demonstration without requesting real geolocation or falling back to a fixture', async () => {
    const getCurrentPosition = vi.fn()
    vi.stubGlobal('isSecureContext', true)
    vi.stubGlobal('navigator', { onLine: true, geolocation: { getCurrentPosition } })
    vi.mocked(fetch).mockImplementation(async (path) => path === '/api/demo'
      ? Response.json({ status: 'unavailable', demonstration_only: true }) : reply(String(path)))
    const { wrapper } = await renderAt('/demo')
    expect(wrapper.get('h1').text()).toBe('Demonstration unavailable')
    expect(wrapper.text()).toContain('Training scenario')
    expect(getCurrentPosition).not.toHaveBeenCalled()
    expect(vi.mocked(fetch).mock.calls.map(([path]) => path).sort()).toEqual(['/api/demo', '/api/health'])
  })

  it('opens the training incident selected by the runtime demonstration API', async () => {
    const getCurrentPosition = vi.fn()
    vi.stubGlobal('navigator', { onLine: true, geolocation: { getCurrentPosition } })
    vi.mocked(fetch).mockImplementation(async (path) => path === '/api/demo'
      ? Response.json({ status: 'available', incident_id: incident.incident_id, forecast_id: 'forecast_demo_01',
        demonstration_only: true, reason: null, selection: 'latest_completed', scenario_id: scenario.scenario_id,
        manifest_url: '/data/forecasts/forecast_demo_01/manifest.json', route_data_available: true }) : reply(String(path)))
    const { wrapper } = await renderAt('/demo')
    expect(wrapper.text()).toContain('Training scenario')
    expect(wrapper.text()).toContain('This training incident has no published forecast yet.')
    expect(vi.mocked(fetch).mock.calls.map(([path]) => path)).toContain(`/api/incidents/${incident.incident_id}`)
    expect(getCurrentPosition).not.toHaveBeenCalled()
  })

  it.each([true, false])('opens a runtime training exercise with route data available = %s', async (routeDataAvailable) => {
    const exercise = cases.demo_available.response
    const files = import.meta.glob<string>('../../../contracts/examples/forecasts/forecast_demo_01/*', {
      eager: true, query: '?raw', import: 'default',
    })
    vi.mocked(fetch).mockImplementation(async (path) => {
      if (path === '/api/demo') return Response.json({ ...exercise, route_data_available: routeDataAvailable })
      if (path === `/api/incidents/${exercise.incident_id}`) return Response.json(cases.incident_active.response)
      if (path === `/api/forecasts/${exercise.forecast_id}`) return Response.json(cases.forecast_completed.response)
      if (path === '/api/routes') return Response.json(cases.no_route.response)
      const raw = files[String(path).replace(/^\/data\//, '../../../contracts/examples/')]
      return raw ? new Response(raw) : reply(String(path))
    })
    const { wrapper } = await renderAt('/demo')
    await vi.waitFor(() => expect(wrapper.find('#citizen-map').exists()).toBe(true))
    expect(wrapper.text()).toContain('Training scenario')
    expect(wrapper.text().includes('Routing data is unavailable for this training incident.')).toBe(!routeDataAvailable)
    expect(wrapper.text().includes('Find driving route')).toBe(routeDataAvailable)
    const posts = vi.mocked(fetch).mock.calls.flatMap(([path, options]) => options?.method === 'POST' ? [path] : [])
    expect(posts).toEqual(routeDataAvailable ? ['/api/routes'] : [])
  })

  it.each([
    { status: 'unexpected' },
    { demonstration_only: false },
    { selection: 'manual' },
    { incident_id: '../bad' },
    { manifest_url: '/data/forecasts/different/manifest.json' },
    { route_data_available: null },
  ])('rejects incompatible discovery response %# without opening an incident', async (override) => {
    vi.mocked(fetch).mockImplementation(async (path) => path === '/api/demo'
      ? Response.json({ ...cases.demo_available.response, ...override }) : reply(String(path)))
    const { wrapper } = await renderAt('/demo')
    expect(wrapper.get('h1').text()).toBe('Demonstration unavailable')
    expect(vi.mocked(fetch).mock.calls.map(([path]) => path).sort()).toEqual(['/api/demo', '/api/health'])
  })

  it('keeps the demo fallback after a discovery network error', async () => {
    vi.mocked(fetch).mockImplementation(async (path) => {
      if (path === '/api/demo') throw new Error('Network disconnected')
      return reply(String(path))
    })
    const { wrapper } = await renderAt('/demo')
    expect(wrapper.get('h1').text()).toBe('Demonstration unavailable')
  })

  it('rejects a current incident passed to the demonstration before loading its forecast', async () => {
    const getCurrentPosition = vi.fn()
    vi.stubGlobal('isSecureContext', true)
    vi.stubGlobal('navigator', { onLine: true, geolocation: { getCurrentPosition } })
    vi.mocked(fetch).mockImplementation(async (path) => path === `/api/scenarios/${scenario.scenario_id}`
      ? Response.json({ ...scenario, scenario_type: 'current' }) : reply(String(path)))
    const { wrapper } = await renderAt(`/demo?incident_id=${incident.incident_id}`)
    expect(wrapper.get('[role="alert"]').text()).toContain('requires a synthetic training scenario')
    expect(getCurrentPosition).not.toHaveBeenCalled()
    expect(vi.mocked(fetch).mock.calls.map(([path]) => path)).toContain(`/api/incidents/${incident.incident_id}`)
  })

  it('keeps a training incident without a published forecast in the demo fallback', async () => {
    const { wrapper } = await renderAt(`/demo?incident_id=${incident.incident_id}`)
    expect(wrapper.get('h1').text()).toBe('Demonstration unavailable')
    expect(wrapper.text()).toContain('This training incident has no published forecast yet.')
    expect(wrapper.find('#citizen-map').exists()).toBe(false)
    expect(vi.mocked(fetch).mock.calls.every(([, options]) => options?.method === 'GET')).toBe(true)
  })

  it('explains a missing incident without opening a synthetic one', async () => {
    const { wrapper } = await renderAt('/citizen?incident_id=unknown_incident')
    expect(wrapper.get('[role="alert"]').text()).toContain('Incident not found')
    expect(wrapper.text()).not.toContain('Mock mode')
    expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).not.toContain(`/api/scenarios/${scenario.scenario_id}`)
  })

  it('retries the incident read without repeating a successful creation', async () => {
    const path = `/api/incidents/${incident.incident_id}`
    let readFailed = false
    vi.mocked(fetch).mockImplementation(async (url) => {
      if (url === path && !readFailed) {
        readFailed = true
        return new Response('Upstream error', { status: 502 })
      }
      return reply(String(url))
    })
    const { wrapper } = await renderAt('/operator')
    await wrapper.findAll('button').find((button) => button.text() === 'Create incident')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('The service could not complete the request. Try again.')
    expect(wrapper.get('a[href^="/citizen"]').attributes('href')).toContain(incident.incident_id)
    await wrapper.findAll('button').find((button) => button.text() === 'Refresh incident')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    const paths = vi.mocked(fetch).mock.calls.map(([url]) => url)
    expect(paths.filter((url) => url === '/api/incidents')).toHaveLength(1)
    expect(paths.filter((url) => url === path)).toHaveLength(2)
  })

  it('starts a forecast in live mode and resumes polling the accepted job after an error', async () => {
    const jobId = 'forecast_live_01'
    const startPath = `/api/incidents/${incident.incident_id}/forecasts`
    const statusPath = `/api/forecasts/${jobId}`
    let polls = 0
    vi.mocked(fetch).mockImplementation(async (url) => {
      if (url === startPath) return Response.json({ forecast_id: jobId, status: 'pending' }, { status: 202 })
      if (url === statusPath) {
        if (++polls === 1) return new Response(null, { status: 503 })
        return Response.json({ forecast_id: jobId, incident_id: incident.incident_id, status: 'failed',
          error: { code: 'engine_unavailable', message: 'The mathematical forecast engines are not available yet.' } })
      }
      return reply(String(url))
    })
    const { wrapper } = await renderAt('/operator')
    await wrapper.findAll('button').find((button) => button.text() === 'Create incident')!.trigger('click')
    await flushPromises()
    await wrapper.get('form:not(.open-incident)').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain(jobId)
    await wrapper.findAll('button').find((button) => button.text() === 'Resume checking')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('engines are not available')
    const calls = vi.mocked(fetch).mock.calls.map(([url]) => url)
    expect(calls.filter((url) => url === startPath)).toHaveLength(1)
    expect(calls.filter((url) => url === statusPath)).toHaveLength(2)
  })

  it('shows the canonical validation message and retains the selected scenario', async () => {
    vi.mocked(fetch).mockImplementation(async (path) => path === '/api/incidents'
      ? Response.json({ error: { code: 'invalid_request', message: 'Check the request fields and types.' } }, { status: 422 })
      : reply(String(path)))
    const { wrapper } = await renderAt('/operator')
    await wrapper.findAll('button').find((button) => button.text() === 'Create incident')!.trigger('click')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe('Check the request fields and types.')
    expect(wrapper.get('select').element.value).toBe(scenario.scenario_id)
    expect(wrapper.find('a[href^="/citizen"]').exists()).toBe(false)
  })

  it('retries a failed health check and catalog read without falling back to fixtures', async () => {
    vi.mocked(fetch).mockImplementation(async () => { throw new Error('ERR_CONNECTION_REFUSED') })
    const { wrapper } = await renderAt('/operator')
    expect(wrapper.text()).toContain('Backend unavailable')
    expect(wrapper.get('[role="alert"]').text()).toContain('Backend is unreachable')
    expect(wrapper.text()).not.toContain('ERR_CONNECTION_REFUSED')
    expect(wrapper.find('.operator-scenario select').exists()).toBe(false)
    vi.mocked(fetch).mockImplementation(async (path) => reply(String(path)))
    await wrapper.findAll('button').find((button) => button.text() === 'Retry connection')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Backend online')
    expect(wrapper.text()).toContain('Synthetic scenario')
  })

  it('renders loading and a refreshable empty catalog', async () => {
    let complete!: (response: Response) => void
    const pending = new Promise<Response>((resolve) => { complete = resolve })
    vi.mocked(fetch).mockImplementation(async (path) => path === '/api/scenarios' ? pending : reply(String(path)))
    const { wrapper } = await renderAt('/operator')
    expect(wrapper.text()).toContain('Loading…')
    expect(wrapper.text()).not.toContain('No scenarios available.')
    complete(Response.json([]))
    await flushPromises()
    expect(wrapper.text()).toContain('No scenarios available.')
    expect(wrapper.findAll('button').map((button) => button.text())).toContain('Refresh scenarios')
  })
})
