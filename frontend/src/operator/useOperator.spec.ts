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

it('reopens an existing incident by ID, switching to its scenario and loading the active forecast', async () => {
  const demo = { scenario_id: 'demo', scenario_type: 'synthetic' }
  const replay = { scenario_id: 'scenario_emsr435', scenario_type: 'historical' }
  const seeded = { incident_id: 'incident_seeded', scenario_id: 'scenario_emsr435', status: 'active', forecast_id: 'replay' }
  services.scenarios.mockResolvedValue([demo, replay])
  services.scenario.mockImplementation(async (id: string) => id === 'demo' ? demo : replay)
  services.incident.mockResolvedValue(seeded)
  services.load.mockResolvedValue({ manifest: { forecast_id: 'replay', scenario_type: 'historical' }, layers: [] })
  let state!: ReturnType<typeof useOperator>
  wrappers.push(mount(defineComponent({
    setup() {
      state = useOperator()
      return () => null
    },
  })))
  await flushPromises()
  expect(state.scenarioId.value).toBe('demo')

  await state.openIncidentById('  incident_seeded ')
  expect(services.incident).toHaveBeenCalledWith('incident_seeded', expect.anything())
  expect(services.createIncident).not.toHaveBeenCalled()
  expect(state.scenarioId.value).toBe('scenario_emsr435')
  expect(state.incident.value?.incident_id).toBe('incident_seeded')
  expect(state.forecast.value?.manifest.forecast_id).toBe('replay')
  expect(state.actionError.value).toBe('')
})

it('rejects a malformed incident ID and reports an unknown incident without changing the scenario', async () => {
  const state = await activeOperator()
  services.incident.mockClear()
  await state.openIncidentById('not an id!')
  expect(services.incident).not.toHaveBeenCalled()
  expect(state.actionError.value).toBe('Enter a valid incident ID.')

  services.incident.mockRejectedValueOnce(new ApiError('Incident not found.', 404, 'incident_not_found'))
  await state.openIncidentById('incident_missing')
  expect(state.actionError.value).toContain('not found')
  expect(state.incident.value?.incident_id).toBe('incident_demo')
})

it('reloads the scenario catalog once when the incident belongs to a scenario built after it loaded', async () => {
  const demo = { scenario_id: 'demo', scenario_type: 'synthetic' }
  const live = { scenario_id: 'scenario_live_1', scenario_type: 'current' }
  const opened = { incident_id: 'incident_live_1', scenario_id: 'scenario_live_1', status: 'active', forecast_id: 'live' }
  services.scenarios.mockResolvedValueOnce([demo]).mockResolvedValue([demo, live])
  services.scenario.mockImplementation(async (id: string) => id === 'demo' ? demo : live)
  services.incident.mockResolvedValue(opened)
  services.load.mockResolvedValue({ manifest: { forecast_id: 'live', scenario_type: 'current' }, layers: [] })
  let state!: ReturnType<typeof useOperator>
  wrappers.push(mount(defineComponent({
    setup() {
      state = useOperator()
      return () => null
    },
  })))
  await flushPromises()
  expect(state.scenarios.value).toHaveLength(1)

  await state.openIncidentById('incident_live_1')
  expect(services.scenarios).toHaveBeenCalledTimes(2)
  expect(state.scenarioId.value).toBe('scenario_live_1')
  expect(state.forecast.value?.manifest.forecast_id).toBe('live')
  expect(state.actionError.value).toBe('')
})
