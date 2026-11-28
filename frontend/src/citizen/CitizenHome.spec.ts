import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CitizenHome from './CitizenHome.vue'

vi.mock('../map/LocationMap.vue', async () => {
  const { defineComponent, h, onMounted } = await import('vue')
  return { __esModule: true, default: defineComponent({
    props: ['location', 'selecting'],
    emits: ['ready', 'selected'],
    setup(props, { emit }) {
      onMounted(() => emit('ready'))
      return () => props.selecting ? h('button', { onClick: () => emit('selected', [24.018, 49.026]) }, 'Tap map') : null
    },
  }) }
})

const mounted: Array<{ unmount: () => void }> = []
const sample = (accuracy: number) => ({
  coords: { longitude: 24.006, latitude: 49.01, accuracy }, timestamp: Date.UTC(2026, 10, 27, 12),
})

async function renderHome(state?: PermissionState, getCurrentPosition?: Geolocation['getCurrentPosition'], secure = true) {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('isSecureContext', secure)
  vi.stubGlobal('navigator', {
    permissions: state ? { query: vi.fn(async () => ({ state })) } : undefined,
    geolocation: getCurrentPosition ? { getCurrentPosition } : undefined,
  })
  const wrapper = mount(CitizenHome, { global: { stubs: { RouterLink: RouterLinkStub } } })
  mounted.push(wrapper)
  await flushPromises()
  return { wrapper, fetch }
}

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount()
  vi.unstubAllGlobals()
})

describe('Citizen location screen', () => {
  it.each(['granted', 'prompt'] as const)('requests a quick position on %s and makes no assessment request', async (state) => {
    const getPosition = vi.fn((success) => success(sample(18)))
    const { wrapper, fetch } = await renderHome(state, getPosition)
    expect(getPosition).toHaveBeenCalledWith(expect.any(Function), expect.any(Function),
      { maximumAge: 30_000, timeout: 5_000, enableHighAccuracy: false })
    expect(wrapper.text()).toContain('Current location available')
    expect(wrapper.text()).toContain('49.01000°, 24.00600°')
    expect(wrapper.text()).toContain('±18 m')
    expect(wrapper.text()).toContain('Position recorded')
    expect(wrapper.text()).toContain('Location assessment unavailable')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('keeps the manual map selection available when permission is denied', async () => {
    const getPosition = vi.fn()
    const { wrapper, fetch } = await renderHome('denied', getPosition)
    expect(wrapper.text()).toContain('Location permission was denied')
    expect(wrapper.text()).toContain('Waiting for a location')
    expect(getPosition).not.toHaveBeenCalled()
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Map point selected')
    expect(wrapper.text()).toContain('49.02600°, 24.01800°')
    expect(wrapper.text()).not.toContain('Estimated accuracy')
    expect(wrapper.text()).toContain('Location assessment unavailable')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('supports an explicit location request and reports low accuracy and refresh', async () => {
    const getPosition = vi.fn().mockImplementationOnce((success) => success(sample(480)))
      .mockImplementationOnce((_, fail) => fail({ code: 3 }))
      .mockImplementationOnce((success) => success(sample(15)))
    const { wrapper } = await renderHome(undefined, getPosition)
    expect(getPosition).not.toHaveBeenCalled()
    await wrapper.get('.citizen-home__primary').trigger('click')
    await flushPromises()
    expect(getPosition).toHaveBeenNthCalledWith(2, expect.any(Function), expect.any(Function),
      { maximumAge: 0, timeout: 10_000, enableHighAccuracy: true })
    expect(wrapper.text()).toContain('Location accuracy is low')
    expect(wrapper.get('.citizen-home__primary').text()).toBe('Update my location')
    await wrapper.get('.citizen-home__primary').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('±15 m')
    expect(wrapper.text()).not.toContain('Location accuracy is low')
  })

  it('keeps a manually selected point when a precise position arrives late', async () => {
    let refine!: PositionCallback
    const getPosition = vi.fn()
      .mockImplementationOnce((success) => success(sample(480)))
      .mockImplementationOnce((success) => { refine = success })
    const { wrapper } = await renderHome('granted', getPosition)
    expect(wrapper.text()).toContain('Improving location accuracy')
    await wrapper.findAll('button').find((button) => button.text() === 'Choose on map')!.trigger('click')
    await wrapper.findAll('button').find((button) => button.text() === 'Tap map')!.trigger('click')
    refine(sample(15) as GeolocationPosition)
    await flushPromises()
    expect(wrapper.text()).toContain('Map point selected')
    expect(wrapper.text()).toContain('49.02600°, 24.01800°')
  })

  it.each([
    [1, 'Location permission was denied'],
    [2, 'Your location could not be obtained'],
    [3, 'Getting your location took too long'],
  ])('reports browser geolocation error %s while retaining the location screen', async (code, message) => {
    let fail: ((error: GeolocationPositionError) => void) | undefined
    const { wrapper } = await renderHome('granted', vi.fn((_, error) => { fail = error }))
    expect(wrapper.text()).toContain('Obtaining your location')
    fail?.({ code } as GeolocationPositionError)
    await flushPromises()
    if (code !== 1) fail?.({ code } as GeolocationPositionError)
    await flushPromises()
    expect(wrapper.text()).toContain(message)
    expect(wrapper.text()).toContain('Waiting for a location')
  })

  it.each([
    [true, 'This browser does not support geolocation'],
    [false, 'Geolocation requires a secure connection'],
  ])('reports unsupported geolocation or insecure contexts', async (secure, message) => {
    const { wrapper } = await renderHome(undefined, undefined, secure)
    expect(wrapper.text()).toContain(message)
    expect(wrapper.get('a[href="/operator"]').text()).toBe('Operator sign-in')
  })
})
