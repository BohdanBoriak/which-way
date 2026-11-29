import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => {
  vi.resetModules()
  vi.doUnmock('./mode')
})

it('labels mock mode with a middle dot', async () => {
  vi.doMock('./mode', () => ({ mockMode: true }))
  const { default: ModeStatus } = await import('./ModeStatus.vue')
  expect(mount(ModeStatus).text()).toBe('Mock mode · Synthetic test data')
})
