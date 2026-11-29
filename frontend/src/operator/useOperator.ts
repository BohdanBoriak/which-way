import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import type { Forecast, Incident, Scenario, ScenarioDetail, StartForecast } from '../api/types'
import { loadForecastData, type ForecastData } from '../map/artifacts'
import { discoverDemo } from '../citizen/demoIncident'
import { mockMode } from '../shared/mode'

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
    if (loadingScenarios.value) return
    loadingScenarios.value = true
    listError.value = ''
    try {
      const result = await api.scenarios(session.signal)
      if (session.signal.aborted) return
      if (!Array.isArray(result)) throw new ApiError('Could not read the scenario catalog.')
      scenarios.value = result
      if (!result.some((item) => item.scenario_id === scenarioId.value)) {
        scenarioId.value = result[0]?.scenario_id ?? ''
      } else if (!scenario.value && !loadingScenario.value) {
        await selectScenario()
      }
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
    const id = scenarioId.value
    if (!id) return
    try {
      const result = await api.scenario(id, controller.signal)
      if (controller.signal.aborted) return
      if (result.scenario_id !== id) throw new ApiError('Could not verify the selected scenario.')
      scenario.value = result
      if (mockMode && result.scenario_type === 'synthetic') {
        const demo = await discoverDemo(controller.signal).catch(() => undefined)
        if (demo?.scenarioId === id && !controller.signal.aborted) await refreshPublished(demo.incidentId, controller.signal)
      }
    } catch (error) {
      if (!controller.signal.aborted) scenarioError.value = describeError(error)
    } finally {
      if (!controller.signal.aborted) loadingScenario.value = false
    }
  }

  async function refreshPublished(id: string, signal: AbortSignal) {
    function checkIncident(current: Incident) {
      if (current?.incident_id !== id || current.scenario_id !== scenarioId.value
        || (current.status === 'created' ? current.forecast_id !== null
          : current.status !== 'active' || typeof current.forecast_id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(current.forecast_id))) {
        throw new ApiError('Could not verify the incident for this scenario.')
      }
    }
    const previousId = forecast.value?.manifest.forecast_id
    try {
      const current = await api.incident(id, signal)
      if (signal.aborted) return
      checkIncident(current)
      incident.value = current
      if (current.forecast_id !== previousId) forecast.value = undefined
      if (current.forecast_id === null) {
        if (previousId) throw new ApiError('This incident no longer has a published forecast. Refresh the incident to check again.')
        return
      }
      const data = await loadForecastData({ ...current, forecast_id: current.forecast_id }, signal)
      if (signal.aborted) return
      if (data.manifest.scenario_type !== scenario.value?.scenario_type) throw new ApiError('Could not verify the forecast scenario type.')
      const confirmed = await api.incident(id, signal)
      if (signal.aborted) return
      checkIncident(confirmed)
      if (confirmed.forecast_id !== current.forecast_id) {
        throw new ApiError('The active forecast changed during verification. Refresh the incident to check again.')
      }
      incident.value = confirmed
      if (!forecast.value) {
        forecast.value = data
        offset.value = 0
      }
    } catch (error) {
      if (!signal.aborted) {
        forecast.value = undefined
        offset.value = 0
      }
      throw error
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
    if (!scenario.value || incident.value || loadingScenario.value) return
    return run(async (signal) => {
      const id = scenarioId.value
      const created = await api.createIncident(id, signal)
      if (signal.aborted) return
      if (created.scenario_id !== id) throw new ApiError('Could not verify the incident for this scenario.')
      incident.value = created
      await refreshPublished(created.incident_id, signal)
    })
  }

  function loadTrainingIncident() {
    if (scenario.value?.scenario_type !== 'synthetic' || incident.value || loadingScenario.value) return
    return run(async (signal) => {
      const demo = await discoverDemo(signal)
      if (signal.aborted) return
      if (!demo || demo.scenarioId !== scenarioId.value) throw new ApiError('No published training forecast is available for this scenario.')
      await refreshPublished(demo.incidentId, signal)
    })
  }

  async function poll(id: string, acceptedId: string, signal: AbortSignal) {
    polling.value = true
    while (!signal.aborted) {
      const result = await api.forecast(acceptedId, signal)
      if (signal.aborted) return
      if (result?.forecast_id !== acceptedId || result.incident_id !== id
        || !['pending', 'running', 'failed', 'completed'].includes(result.status)) {
        throw new ApiError('Could not verify the forecast for this incident.')
      }
      jobStatus.value = result.status
      if (result.status === 'failed') {
        throw new ApiError(result.error.message, null, result.error.code)
      }
      if (result.status === 'completed') {
        await refreshPublished(id, signal)
        if (!signal.aborted && incident.value?.forecast_id !== acceptedId) {
          throw new ApiError('The published forecast has not been confirmed for this incident. Resume checking.')
        }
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
      if (accepted?.status !== 'pending' || typeof accepted.forecast_id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(accepted.forecast_id)) {
        throw new ApiError('The request was sent, but the forecast job could not be confirmed. Refresh the incident before trying again.')
      }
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

  // Reopens an existing incident (for example the one created by deploy/local/seed_demo.py) with the existing
  // getIncident call: switches to its scenario if needed, then loads its active forecast through refreshPublished.
  async function openIncidentById(raw: string) {
    const id = raw.trim()
    if (busy.value || loadingScenario.value) return
    actionError.value = ''
    if (!/^[A-Za-z0-9_-]+$/.test(id)) {
      actionError.value = 'Enter a valid incident ID.'
      return
    }
    if (incident.value?.incident_id === id) return
    busy.value = true
    let found: Incident
    try {
      found = await api.incident(id, session.signal)
      if (found?.incident_id !== id) throw new ApiError('Could not verify the incident for this ID.')
      // A live scenario built after the catalog loaded (for example from the citizen live route) is not listed yet.
      if (!scenarios.value.some((item) => item.scenario_id === found.scenario_id)) await fetchScenarios()
      if (session.signal.aborted) return
      if (!scenarios.value.some((item) => item.scenario_id === found.scenario_id)) {
        throw new ApiError('This incident belongs to a scenario that is not available here.')
      }
    } catch (error) {
      if (!session.signal.aborted) actionError.value = describeError(error)
      return
    } finally {
      busy.value = false
    }
    if (found.scenario_id !== scenarioId.value) {
      scenarioId.value = found.scenario_id
      await selectionDone
    } else if (incident.value) {
      // Same scenario, different incident: start from a clean scenario state.
      await (selectionDone = selectScenario())
    }
    if (scenario.value?.scenario_id !== found.scenario_id || scenarioError.value) return
    return run((signal) => refreshPublished(id, signal))
  }

  let selectionDone: Promise<void> = Promise.resolve()
  watch(scenarioId, () => { selectionDone = selectScenario() }, { flush: 'sync' })
  onMounted(fetchScenarios)
  onBeforeUnmount(() => {
    session.abort()
    selection?.abort()
    work?.abort()
  })

  return {
    scenarios, scenarioId, scenario, incident, forecast, offset, jobId, jobStatus, loadingScenarios,
    loadingScenario, busy, polling, listError, scenarioError, actionError, fetchScenarios, selectScenario,
    createIncident, loadTrainingIncident, openIncidentById, startForecast, retryPolling, refresh, stopPolling: () => work?.abort(),
  }
}
