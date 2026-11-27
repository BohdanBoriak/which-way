import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import App from '../App.vue'
import { createAppRouter } from './index'

// jsdom has no WebGL, so MapLibre is replaced with a minimal test double.
vi.mock('maplibre-gl', () => {
  class MapLibreMap {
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
  await flushPromises()
  return { wrapper, router }
}

describe('app routes', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json({ status: 'ok' })))
  })
  afterEach(() => vi.unstubAllGlobals())

  it('renders the Operator Dashboard at /operator', async () => {
    const { wrapper } = await renderAt('/operator')
    expect(wrapper.find('h1').text()).toContain('Operator Dashboard')
    expect(wrapper.find('[aria-label="Operator map"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Backend online')
  })

  it('renders the Citizen Interface at /citizen', async () => {
    const { wrapper } = await renderAt('/citizen')
    expect(wrapper.find('[aria-label="Evacuation map"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Not a certified evacuation system')
  })

  it('redirects the root path to /operator', async () => {
    const { router } = await renderAt('/')
    expect(router.currentRoute.value.path).toBe('/operator')
  })
})
