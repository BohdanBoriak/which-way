import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { describeError } from '../api/client'
import { api } from '../api/operations'
import type { Forecast, Incident, Scenario, ScenarioDetail, StartForecast } from '../api/types'
import { loadForecastData, type ForecastData } from '../map/artifacts'

function waitForPoll(signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    if (signal.aborted) return resolve()
    const timer = window.setTimeout(finish, 2000)
    function finish() {
      window.clearTimeout(timer)
      signal.removeEventListener('abort', finish)
      resolve()
    }
    signal.addEventListener('abort', finish, { once: true })
  })
}

export function useOperator() {
  const scenarios = ref<Scenario[]>([])
  const scenarioId = ref('')
  const scenario = ref<ScenarioDetail>()
  const incident = ref<Incident>()
  const forecast = shallowRef<ForecastData>()
  const offset = ref(0)
  const jobId = ref('')
  const jobStatus = ref<Forecast['status']>()
  const loadingScenarios = ref(false)
  const loadingScenario = ref(false)
  const busy = ref(false)
  const polling = ref(false)
  const listError = ref('')
  const scenarioError = ref('')
  const actionError = ref('')
  const session = new AbortController()
  let selection: AbortController | undefined
  let work: AbortController | undefined

  async function fetchScenarios() {
    loadingScenarios.value = true
    listError.value = ''
    try {
      const result = await api.scenarios(session.signal)
      if (session.signal.aborted) return
      scenarios.value = result
      scenarioId.value = result[0]?.scenario_id ?? ''
    } catch (error) {
      if (!session.signal.aborted) listError.value = describeError(error)
    } finally {
      loadingScenarios.value = false
    }
  }

  async function selectScenario() {
    selection?.abort()
    work?.abort()
    const controller = selection = new AbortController()
    scenario.value = undefined
    incident.value = undefined
    forecast.value = undefined
    offset.value = 0
    jobId.value = ''
    jobStatus.value = undefined
    scenarioError.value = ''
    actionError.value = ''
    busy.value = false
    polling.value = false
    loadingScenario.value = Boolean(scenarioId.value)
    if (!scenarioId.value) return
    try {
      const result = await api.scenario(scenarioId.value, controller.signal)
      if (!controller.signal.aborted) scenario.value = result
    } catch (error) {
      if (!controller.signal.aborted) scenarioError.value = describeError(error)
    } finally {
      if (!controller.signal.aborted) loadingScenario.value = false
    }
  }

  async function refreshPublished(id: string, signal: AbortSignal) {
    const current = await api.incident(id, signal)
    if (signal.aborted) return
    if (current.incident_id !== id || current.scenario_id !== scenarioId.value) {
      throw new Error('Incident does not match the current selection.')
    }
    incident.value = current
    if (current.forecast_id === forecast.value?.manifest.forecast_id) return
    forecast.value = undefined
    if (current.forecast_id === null) return
    const data = await loadForecastData({ ...current, forecast_id: current.forecast_id }, signal)
    if (!signal.aborted) {
      forecast.value = data
      offset.value = 0
    }
  }

  async function run(action: (signal: AbortSignal) => Promise<void>) {
    if (busy.value) return
    const controller = work = new AbortController()
    busy.value = true
    actionError.value = ''
    try {
      await action(controller.signal)
    } catch (error) {
      if (!controller.signal.aborted) actionError.value = describeError(error)
    } finally {
      if (work === controller) {
        busy.value = false
        polling.value = false
      }
    }
  }

  function createIncident() {
    return run(async (signal) => {
      const id = scenarioId.value
      const created = await api.createIncident(id, signal)
      if (signal.aborted) return
      if (created.scenario_id !== id) throw new Error('Created incident does not match the scenario.')
      incident.value = created
      if (created.forecast_id) await refreshPublished(created.incident_id, signal)
    })
  }

  async function poll(id: string, acceptedId: string, signal: AbortSignal) {
    polling.value = true
    while (!signal.aborted) {
      const result = await api.forecast(acceptedId, signal)
      if (signal.aborted) return
      if (result.forecast_id !== acceptedId || result.incident_id !== id) {
        throw new Error('Forecast status does not match the current job.')
      }
      jobStatus.value = result.status
      if (result.status === 'failed') {
        throw new Error(`${result.error.message} (${result.error.code})`)
      }
      if (result.status === 'completed') {
        await refreshPublished(id, signal)
        return
      }
      await waitForPoll(signal)
    }
  }

  function startForecast(body: StartForecast) {
    const id = incident.value?.incident_id
    if (!id) return
    return run(async (signal) => {
      const accepted = await api.startForecast(id, body, signal)
      if (signal.aborted) return
      jobId.value = accepted.forecast_id
      jobStatus.value = accepted.status
      await poll(id, accepted.forecast_id, signal)
    })
  }

  function retryPolling() {
    const id = incident.value?.incident_id
    const acceptedId = jobId.value
    if (id && acceptedId) return run((signal) => poll(id, acceptedId, signal))
  }

  function refresh() {
    const id = incident.value?.incident_id
    if (id) return run((signal) => refreshPublished(id, signal))
  }

  watch(scenarioId, selectScenario, { flush: 'sync' })
  onMounted(fetchScenarios)
  onBeforeUnmount(() => {
    session.abort()
    selection?.abort()
    work?.abort()
  })

  return {
    scenarios, scenarioId, scenario, incident, forecast, offset, jobId, jobStatus, loadingScenarios,
    loadingScenario, busy, polling, listError, scenarioError, actionError, fetchScenarios, selectScenario,
    createIncident, startForecast, retryPolling, refresh, stopPolling: () => work?.abort(),
  }
}
