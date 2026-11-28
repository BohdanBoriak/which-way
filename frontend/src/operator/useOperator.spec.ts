import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { useOperator } from './useOperator'

const services = vi.hoisted(() => ({
  scenarios: vi.fn(), scenario: vi.fn(), createIncident: vi.fn(), incident: vi.fn(), load: vi.fn(),
}))
vi.mock('../api/operations', () => ({ api: services }))
vi.mock('../map/artifacts', () => ({ loadForecastData: services.load }))

const active = { incident_id: 'incident_demo', scenario_id: 'demo', status: 'active', forecast_id: 'first' }
const data = { manifest: { forecast_id: 'first', scenario_type: 'synthetic' }, layers: [] }
const wrappers: { unmount(): void }[] = []

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  vi.resetAllMocks()
})

async function activeOperator() {
  const scenario = { scenario_id: 'demo', scenario_type: 'synthetic' }
  services.scenarios.mockResolvedValue([scenario])
  services.scenario.mockResolvedValue(scenario)
  services.createIncident.mockResolvedValue(active)
  services.incident.mockResolvedValue(active)
  services.load.mockResolvedValue(data)
  let state!: ReturnType<typeof useOperator>
  wrappers.push(mount(defineComponent({
    setup() {
      state = useOperator()
      return () => null
    },
  })))
  await flushPromises()
  await state.createIncident()
  expect(state.forecast.value?.manifest.forecast_id).toBe('first')
  return state
}

it('revalidates an unchanged forecast, withdraws it on integrity failure, and retries', async () => {
  const state = await activeOperator()
  state.offset.value = 900
  await state.refresh()
  expect(services.load).toHaveBeenCalledTimes(2)
  expect(state.offset.value).toBe(900)

  services.load.mockRejectedValueOnce(new ApiError('Forecast unavailable: the forecast is not published'))
  await state.refresh()
  expect(state.forecast.value).toBeUndefined()
  expect(state.offset.value).toBe(0)
  expect(state.actionError.value).toContain('forecast is not published')

  await state.refresh()
  expect(state.forecast.value?.manifest.forecast_id).toBe('first')
  expect(state.actionError.value).toBe('')
})

it('withdraws the forecast when the active pointer changes during artifact validation', async () => {
  const state = await activeOperator()
  services.incident.mockResolvedValueOnce(active).mockResolvedValue({ ...active, forecast_id: 'replacement' })
  await state.refresh()
  expect(state.forecast.value).toBeUndefined()
  expect(state.actionError.value).toContain('active forecast changed')

  services.load.mockResolvedValue({ ...data, manifest: { ...data.manifest, forecast_id: 'replacement' } })
  await state.refresh()
  expect(state.forecast.value?.manifest.forecast_id).toBe('replacement')
})

it.each([{ ...active, incident_id: 'another' }, { ...active, forecast_id: null }])(
  'withdraws the displayed forecast when the incident identity or state is inconsistent',
  async (invalid) => {
    const state = await activeOperator()
    services.incident.mockResolvedValueOnce(invalid)
    await state.refresh()
    expect(state.forecast.value).toBeUndefined()
    expect(state.actionError.value).toContain('Could not verify the incident')
    expect(services.load).toHaveBeenCalledTimes(1)
  },
)
