import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import type { ThermalObservation } from '../citizen/locationAssessment'
import type { LiveFires } from '../api/liveFires'
import LocationMap from './LocationMap.vue'

const liveLayer: LiveFires = {
  status: 'available', reason: null, attribution: 'NASA FIRMS acknowledgement', latestObservationAt: '2026-11-27T11:00:00Z',
  sources: [{ id: 'firms_viirs_noaa20_nrt', name: 'NASA FIRMS VIIRS NOAA-20 NRT', status: 'current', updatedAt: '2026-11-27T11:20:00Z' }],
  count: 1, truncated: false,
  hotspots: [{ coordinates: [24.5, 49.1], sourceId: 'firms_viirs_noaa20_nrt', observedAt: '2026-11-27T11:00:00Z', confidence: 'high', frpMw: 12 }],
}

const fakeMap = vi.hoisted(() => ({
  addSource: vi.fn(), addLayer: vi.fn(), on: vi.fn(), getSource: vi.fn(), fitBounds: vi.fn(),
  jumpTo: vi.fn(), getZoom: vi.fn(), getContainer: vi.fn(() => ({ clientWidth: 800, clientHeight: 600 })),
  getBounds: vi.fn((): Record<string, () => number> => ({ getWest: () => 24, getSouth: () => 48, getEast: () => 26, getNorth: () => 50 })),
}))
const liveFires = vi.hoisted(() => vi.fn())

vi.mock('../api/operations', () => ({ api: { liveFires } }))

vi.mock('./MapView.vue', async () => {
  const { defineComponent, onMounted } = await import('vue')
  return { default: defineComponent({
    emits: ['ready'],
    setup(_, { emit }) {
      onMounted(() => emit('ready', fakeMap))
      return () => null
    },
  }) }
})

it('updates and clears a dedicated point layer using the backend coordinates', async () => {
  liveFires.mockResolvedValue({ ...liveLayer, status: 'unavailable', reason: 'provider_unavailable', hotspots: [], count: 0 })
  const sourceId = 'satellite-thermal-anomalies'
  const setData = vi.fn()
  fakeMap.getSource.mockImplementation((id: string) => id === sourceId ? { setData } : undefined)
  const observation: ThermalObservation = {
    id: 'obs_01', coordinates: [24.05, 49.02], observedAt: '2026-11-27T10:00:00Z',
    distanceM: 3405.3, confidence: 'nominal', source: 'NASA FIRMS',
  }
  const wrapper = mount(LocationMap, {
    props: { selecting: false, location: { source: 'manual', coordinates: [24.018, 49.026], timestamp: 0 } },
  })
  try {
    expect(fakeMap.addSource).toHaveBeenCalledWith('citizen-position', expect.anything())
    expect(fakeMap.addSource).toHaveBeenCalledWith(sourceId, {
      type: 'geojson', data: { type: 'FeatureCollection', features: [] },
    })
    expect(fakeMap.addLayer).toHaveBeenCalledWith(expect.objectContaining({ id: sourceId, source: sourceId, type: 'circle' }))
    await wrapper.setProps({ observations: [observation] })
    expect(setData).toHaveBeenLastCalledWith({
      type: 'FeatureCollection',
      features: [{ type: 'Feature', id: observation.id, geometry: { type: 'Point', coordinates: [24.05, 49.02] }, properties: {} }],
    })
    await wrapper.get('button').trigger('click')
    expect(fakeMap.fitBounds.mock.calls[0]?.[0].toArray()).toEqual([[24.018, 49.02], [24.05, 49.026]])
    // The bottom edge carries the live-fires note and attribution, so the fit keeps a larger bottom margin.
    expect(fakeMap.fitBounds.mock.calls[0]?.[1].padding).toEqual({ top: 84, bottom: 156, left: 96, right: 96 })
    await wrapper.setProps({ observations: undefined })
    expect(setData).toHaveBeenLastCalledWith({ type: 'FeatureCollection', features: [] })
    expect(wrapper.find('button').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

it('loads live hotspots for the visible map area and shows an honest caption', async () => {
  vi.useFakeTimers()
  const setData = vi.fn()
  fakeMap.getSource.mockImplementation((id: string) => id === 'live-fire-hotspots' ? { setData } : undefined)
  fakeMap.on.mockClear()
  liveFires.mockReset()
  liveFires.mockResolvedValue(liveLayer)
  const wrapper = mount(LocationMap, { props: { selecting: false } })
  try {
    expect(liveFires).toHaveBeenCalledOnce()
    expect(liveFires.mock.calls[0]?.[0]).toEqual([24, 48, 26, 50])
    await vi.advanceTimersByTimeAsync(0)
    expect(setData).toHaveBeenLastCalledWith({
      type: 'FeatureCollection',
      features: [{ type: 'Feature', geometry: { type: 'Point', coordinates: [24.5, 49.1] },
        properties: { confidence: 'high', frp_mw: 12, observed_at: '2026-11-27T11:00:00Z' } }],
    })
    const text = wrapper.get('.location-map__live').text()
    expect(text).toContain('NASA FIRMS VIIRS')
    expect(text).toContain('No points does not mean no fire.')
    expect(text).toContain('NASA FIRMS acknowledgement')

    const moveend = fakeMap.on.mock.calls.find(([event]) => event === 'moveend')?.[1] as () => void
    fakeMap.getBounds.mockReturnValue({ getWest: () => 30, getSouth: () => 48, getEast: () => 32, getNorth: () => 50 })
    liveFires.mockRejectedValue(new Error('offline'))
    moveend()
    moveend()
    vi.advanceTimersByTime(599)
    expect(liveFires).toHaveBeenCalledOnce()
    await vi.advanceTimersByTimeAsync(1)
    expect(liveFires).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(0)
    expect(wrapper.get('.location-map__live').text()).toBe('Satellite fire data is unavailable right now.')
  } finally {
    wrapper.unmount()
    vi.useRealTimers()
  }
})
