import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, nextTick, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { parseManualCoordinates } from './browserLocation'
import { PENDING_START_TTL_MS, savePendingStart, takePendingStart, useQueryStart } from './queryStart'

afterEach(() => sessionStorage.clear())

describe('pending start hand-over', () => {
  it('is consumed once and then deleted', () => {
    savePendingStart('incident_1', [30.5, 50.4])
    expect(takePendingStart('incident_2')).toBeUndefined()
    expect(takePendingStart('incident_1')).toEqual([30.5, 50.4])
    expect(takePendingStart('incident_1')).toBeUndefined()
    expect(sessionStorage.length).toBe(0)
  })

  it('drops expired or invalid entries', () => {
    savePendingStart('incident_1', [30.5, 50.4], 1_000)
    expect(takePendingStart('incident_1', 1_000 + PENDING_START_TTL_MS + 1)).toBeUndefined()
    sessionStorage.setItem('ww.pending-start.incident_1', JSON.stringify({ position: [300, 50], savedAt: Date.now() }))
    expect(takePendingStart('incident_1')).toBeUndefined()
    sessionStorage.setItem('ww.pending-start.incident_1', '{broken')
    expect(takePendingStart('incident_1')).toBeUndefined()
    expect(sessionStorage.length).toBe(0)
  })

  it('falls back to memory when sessionStorage is blocked', () => {
    const blocked = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked') })
    savePendingStart('incident_1', [30.5, 50.4])
    blocked.mockRestore()
    expect(takePendingStart('incident_1')).toEqual([30.5, 50.4])
    expect(takePendingStart('incident_1')).toBeUndefined()
  })
})

async function harness(path: string, ready = true) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/citizen', name: 'citizen', component: { render: () => null } }] })
  await router.push(path)
  const confirmManual = vi.fn()
  const calculate = vi.fn()
  const forecastReady = ref(ready)
  const Host = defineComponent({
    setup() {
      const incidentId = ref(String(router.currentRoute.value.query.incident_id ?? ''))
      useQueryStart({
        query: () => router.currentRoute.value.query, incidentId, currentScenario: ref(true),
        forecastReady: () => forecastReady.value, confirmManual, calculate,
      })
      return () => null
    },
  })
  const wrapper = mount(Host, { global: { plugins: [router] } })
  await router.isReady()
  await nextTick()
  return { router, wrapper, confirmManual, calculate, forecastReady }
}

describe('route view start', () => {
  it('applies the pending start once without coordinates in the URL', async () => {
    savePendingStart('incident_1', [30.5, 50.4])
    const { router, wrapper, confirmManual, calculate, forecastReady } = await harness('/citizen?incident_id=incident_1', false)
    expect(confirmManual).not.toHaveBeenCalled()
    expect(Object.keys(sessionStorage).filter((key) => key.startsWith('ww.pending-start.'))).toEqual([])
    forecastReady.value = true
    await nextTick()
    expect(confirmManual).toHaveBeenCalledExactlyOnceWith(30.5, 50.4)
    expect(calculate).toHaveBeenCalledOnce()
    expect(router.currentRoute.value.fullPath).toBe('/citizen?incident_id=incident_1')
    wrapper.unmount()
    // A reload or a second visit does not apply the old point again.
    const second = await harness('/citizen?incident_id=incident_1')
    expect(second.confirmManual).not.toHaveBeenCalled()
    second.wrapper.unmount()
  })

  it('applies a legacy lon/lat link once and strips the coordinates from the URL', async () => {
    const { router, wrapper, confirmManual } = await harness('/citizen?incident_id=incident_1&lon=30.500000&lat=50.400000')
    await vi.waitFor(() => expect(router.currentRoute.value.fullPath).toBe('/citizen?incident_id=incident_1'))
    expect(confirmManual).toHaveBeenCalledExactlyOnceWith(30.5, 50.4)
    expect(router.currentRoute.value.fullPath).not.toMatch(/lon|lat|30\.5|50\.4/)
    wrapper.unmount()
  })
})

describe('manual coordinates', () => {
  it.each([
    ['50.4501', '30.5234', [30.5234, 50.4501]],
    ['-33,86', '151,2', [151.2, -33.86]],
    [' 90 ', '-180', [-180, 90]],
  ])('accepts %s, %s', (lat, lon, position) => {
    expect(parseManualCoordinates(lat, lon)).toEqual({ ok: true, position })
  })

  it.each([
    ['', '30', 'latitude'], ['91', '30', 'latitude'], ['abc', '30', 'latitude'], ['1e2', '30', 'latitude'],
    ['50', '', 'longitude'], ['50', '180.1', 'longitude'], ['50', '30.5.1', 'longitude'],
  ])('rejects %s, %s on the %s field', (lat, lon, field) => {
    expect(parseManualCoordinates(lat, lon)).toMatchObject({ ok: false, field })
  })
})
