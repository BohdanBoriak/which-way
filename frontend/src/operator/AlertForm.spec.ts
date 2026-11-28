import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, expect, it, vi } from 'vitest'
import AlertForm from './AlertForm.vue'

const alerts = vi.hoisted(() => ({ encodeAlert: vi.fn(), decodeAlert: vi.fn() }))
vi.mock('../api/operations', () => ({ api: alerts }))

const reference = '2026-11-27T12:00:00Z'
const payload = 'DeI2GWBAJsW5kRQYsAD+AA=='
const profile = {
  specification_version: '1.2', demonstration_only: true, validation: { status: 'valid', warnings: [] },
}
const decoded = {
  ...profile,
  alert: {
    hazard_type: 'wildfire', recommended_action: 'evacuate', onset_time: '2026-11-27T12:15:00Z',
    duration_band: 'under_6_hours', area: {
      center: { type: 'Point', coordinates: [24.018013, 49.025864] },
      semi_major_axis_m: 1021, semi_minor_axis_m: 755, azimuth_deg: 0,
    },
  },
}
const wrappers: { unmount(): void }[] = []

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  vi.resetAllMocks()
  vi.unstubAllGlobals()
})

async function form() {
  alerts.encodeAlert.mockResolvedValue({ ...profile, encoded_message: payload })
  alerts.decodeAlert.mockResolvedValue(decoded)
  const component = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(), routes: [{ path: '/', component }, { path: '/citizen', name: 'citizen', component }],
  })
  await router.push('/')
  const wrapper = mount(AlertForm, {
    props: { bounds: [24, 49, 24.04, 49.04], scenarioId: 'scenario_demo_01', referenceTime: reference, incidentId: 'demo' },
    global: { plugins: [router] },
  })
  wrappers.push(wrapper)
  return wrapper
}

it('requires a matched decode before handoff and accepts expected CAMF quantization', async () => {
  const wrapper = await form()
  await wrapper.get('#encode-alert').trigger('submit')
  await flushPromises()
  expect(wrapper.find('[aria-label="Citizen handoff"]').exists()).toBe(false)
  await wrapper.findAll('button').find((button) => button.text() === 'Decode encoded payload')!.trigger('click')
  await flushPromises()
  expect(alerts.decodeAlert).toHaveBeenCalledWith({
    specification_version: '1.2', demonstration_only: true, encoded_message: payload, reference_time: reference,
  }, expect.any(AbortSignal))
  expect(wrapper.text()).toContain('1021 × 755')
  const handoff = wrapper.get('[aria-label="Citizen handoff"]')
  expect(handoff.get('a').attributes('href')).toBe('/citizen?incident_id=demo')
  const writeText = vi.fn().mockResolvedValue(undefined)
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  await handoff.get('button').trigger('click')
  await flushPromises()
  expect(writeText).toHaveBeenCalledWith(new URL('/citizen?incident_id=demo', window.location.origin).href)
  expect(handoff.text()).toContain('Citizen link copied')
  await wrapper.get('textarea').setValue('AA==')
  expect(wrapper.find('[aria-label="Citizen handoff"]').exists()).toBe(false)
})

it('withholds a mismatched or unsupported decode and invalidates past verification on context changes', async () => {
  const wrapper = await form()
  alerts.decodeAlert.mockResolvedValueOnce({ ...decoded, alert: { ...decoded.alert, onset_time: '2026-12-04T12:15:00Z' } })
  await wrapper.get('#encode-alert').trigger('submit')
  await flushPromises()
  const decode = () => wrapper.findAll('button').find((button) => button.text() === 'Decode encoded payload')!.trigger('click')
  await decode()
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('does not match')
  expect(wrapper.find('[aria-label="Citizen handoff"]').exists()).toBe(false)

  await decode()
  await flushPromises()
  expect(wrapper.find('[aria-label="Citizen handoff"]').exists()).toBe(true)
  alerts.decodeAlert.mockResolvedValueOnce({ ...decoded, demonstration_only: false })
  await decode()
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('Invalid demonstration response')
  expect(wrapper.find('[aria-label="Citizen handoff"]').exists()).toBe(false)
  await wrapper.setProps({ incidentId: 'replacement' })
  expect(wrapper.find('pre').exists()).toBe(false)
})

it('displays a valid unrelated decode without confirming a round trip', async () => {
  const wrapper = await form()
  await wrapper.get('textarea').setValue(payload)
  await wrapper.get('textarea').element.form?.dispatchEvent(new Event('submit', { cancelable: true }))
  await flushPromises()
  expect(wrapper.text()).toContain('under 6 hours')
  expect(wrapper.find('[aria-label="Citizen handoff"]').exists()).toBe(false)
})
