import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import type { ThermalObservation } from '../citizen/locationAssessment'
import LocationMap from './LocationMap.vue'

const fakeMap = vi.hoisted(() => ({
  addSource: vi.fn(), addLayer: vi.fn(), on: vi.fn(), getSource: vi.fn(), fitBounds: vi.fn(),
  jumpTo: vi.fn(), getZoom: vi.fn(),
}))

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
    await wrapper.setProps({ observations: undefined })
    expect(setData).toHaveBeenLastCalledWith({ type: 'FeatureCollection', features: [] })
    expect(wrapper.find('button').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})
