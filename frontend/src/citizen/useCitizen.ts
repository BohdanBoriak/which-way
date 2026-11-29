import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Ref } from 'vue'
import { ApiError, describeError, isConnectionError } from '../api/client'
import { api } from '../api/operations'
import { eligibleDestination, validPosition, verifyRouteDestination } from '../api/routeResult'
import type { Incident, Point, RouteOptions, ScenarioDetail, TravelMode } from '../api/types'
import { confirmPublishedForecast, forecastDestinations, loadForecastData, type ForecastData } from '../map/artifacts'
import { frameForDeparture } from '../map/forecastFrame'
import { mockMode } from '../shared/mode'
import { atOffset, fromUtcInput, utcInput } from '../shared/time'
import { actionState, initialAction, transition, type ActionEvent } from './action/engine'
import { BrowserLocationError, locationAvailability, readBrowserLocation } from './browserLocation'
import { locationIssues } from './locationCopy'
import { defaultTravelMode, modeSupported, travelModes } from './travelOptions'

export function useCitizen(incidentId: Ref<string>) {
  const incident = ref<Incident>()
  const scenario = ref<ScenarioDetail>()
  const forecast = shallowRef<ForecastData>()
  const offset = ref(0)
  const routeDeparture = ref('')
  const verifiedAt = ref('')
  const start = ref('')
  const departure = ref('')
  const destination = ref('')
  const manualPosition = ref<Point>()
  // The origin sent with the current route request, so the map can show an attached start's access leg.
  const routeOrigin = ref<Point>()
  // Car and walking alternatives for the current request; `route` is always the selected one.
  const routeOptions = shallowRef<RouteOptions>()
  const travelMode = ref<TravelMode>('driving')
  const locating = ref(false)
  const locationError = ref('')
  const loading = ref(false)
  const routing = ref(false)
  const loadError = ref('')
  const routeError = ref('')
  const action = shallowRef(initialAction)
  let refreshRequest: AbortController | undefined
  let routeRequest: AbortController | undefined
  let windowTimer = 0
  let expiryTimer: number | undefined
  let submitted = false

  const state = computed(() => actionState(action.value))
  const route = computed(() => action.value.route ?? undefined)
  const destinations = computed(() => forecastDestinations(forecast.value)
    .filter((destination) => eligibleDestination(destination, scenario.value?.scenario_type)))
  const origins = computed(() => scenario.value?.demonstration_start_positions ?? [])
  const currentScenario = computed(() => scenario.value?.scenario_type === 'current')
  const syntheticScenario = computed(() => scenario.value?.scenario_type === 'synthetic')
  const point = computed(() => {
    if (start.value === 'manual' && !syntheticScenario.value) return manualPosition.value
    return origins.value.find(({ id }) => id === start.value)?.position
  })
  const canLocate = !mockMode && locationAvailability() === undefined

  function dispatch(event: ActionEvent) {
    action.value = transition(action.value, event)
    if (event.type === 'arrival_confirmed' && action.value.progress === 'arrived') submitted = false
  }

  function cancelRoute() {
    routeRequest?.abort()
    routeDeparture.value = ''
    routeOrigin.value = undefined
    routeOptions.value = undefined
    routeError.value = ''
    routing.value = false
    locating.value = false
  }

  function revokeVerification() {
    cancelRoute()
    verifiedAt.value = ''
    dispatch({ type: 'verification_failed' })
  }

  function markDisconnected() {
    revokeVerification()
    dispatch({ type: 'connection_changed', connected: false })
  }

  function reset() {
    refreshRequest?.abort()
    refreshRequest = undefined
    submitted = false
    cancelRoute()
    action.value = initialAction
    manualPosition.value = undefined
    locationError.value = ''
    locating.value = false
    incident.value = undefined
    scenario.value = undefined
    forecast.value = undefined
    offset.value = 0
    verifiedAt.value = ''
    loading.value = false
    loadError.value = ''
    start.value = ''
    destination.value = ''
    departure.value = ''
  }

  function forecastWindowEnd() {
    const manifest = forecast.value?.manifest
    // Historical and synthetic playback use the scenario clock. Source freshness has a separate policy.
    return manifest?.scenario_type === 'current'
      ? Date.parse(manifest.forecast_reference_time) + manifest.forecast_horizon_s * 1000 : undefined
  }

  function checkForecastWindow() {
    const end = forecastWindowEnd()
    if (end !== undefined && Date.now() >= end && !action.value.stale) {
      cancelRoute()
      dispatch({ type: 'freshness_changed', stale: true })
    }
  }

  function scheduleExpiry() {
    window.clearTimeout(expiryTimer)
    expiryTimer = undefined
    const end = forecastWindowEnd()
    if (end === undefined) return
    const remaining = end - Date.now()
    if (remaining <= 0) checkForecastWindow()
    else expiryTimer = window.setTimeout(scheduleExpiry, Math.min(remaining, 2_147_483_647))
  }

  async function calculate() {
    checkForecastWindow()
    const current = forecast.value?.manifest
    if (!current || routing.value || loading.value || !action.value.forecastReady || !action.value.connected
      || action.value.stale || action.value.officialInstruction || action.value.progress === 'arrived') return
    const live = currentScenario.value
    const manual = live ? manualPosition.value : undefined
    if (live ? !canLocate && !manual : !point.value || !departure.value) return
    cancelRoute()
    dispatch({ type: 'route_request_changed' })
    submitted = true
    const controller = routeRequest = new AbortController()
    routing.value = true
    try {
      locating.value = live && !manual
      const origin: Point | undefined = live
        ? manual ?? { type: 'Point', coordinates: (await readBrowserLocation()).coordinates }
        : point.value
      if (!origin || controller.signal.aborted) return
      locating.value = false
      checkForecastWindow()
      if (controller.signal.aborted) return
      const departureTime = live ? new Date().toISOString() : fromUtcInput(departure.value)
      routeOrigin.value = origin
      const options = await api.routeOptions({
        incident_id: current.incident_id, forecast_id: current.forecast_id,
        origin, departure_time: departureTime,
        ...(destination.value && { destination_id: destination.value }),
      }, controller.signal)
      checkForecastWindow()
      if (controller.signal.aborted) return
      for (const mode of travelModes) {
        const result = options[mode]
        if (result.forecast_id !== current.forecast_id) throw new ApiError('Route response belongs to a different forecast.')
        if (result.status !== 'route_found') continue
        verifyRouteDestination(result, current.scenario_type, forecastDestinations(forecast.value))
        const frame = frameForDeparture(current, departureTime)
        if (frame === undefined || frameForDeparture(current, result.estimated_arrival_time) === undefined) {
          throw new ApiError('The route falls outside the published forecast window.')
        }
        offset.value = frame
        routeDeparture.value = departureTime
      }
      routeOptions.value = options
      travelMode.value = defaultTravelMode(options)
      dispatch({ type: 'route_resolved', route: options[travelMode.value] })
    } catch (error) {
      if (!controller.signal.aborted) {
        if (isConnectionError(error)) markDisconnected()
        routeError.value = error instanceof BrowserLocationError ? locationIssues[error.issue]
          : error instanceof ApiError && error.status === 404 && !error.code
            ? 'Routing is not available from this backend yet.' : describeError(error)
      }
    } finally {
      if (routeRequest === controller) {
        routing.value = false
        locating.value = false
      }
    }
  }

  async function refresh() {
    if (!incidentId.value || refreshRequest) return
    if (!navigator.onLine) {
      markDisconnected()
      return
    }

    const id = incidentId.value
    const controller = refreshRequest = new AbortController()
    const { signal } = controller
    const reconnecting = !action.value.connected
    const verificationWasLost = !action.value.forecastReady
    loading.value = true
    loadError.value = ''
    const timeout = window.setTimeout(() => {
      if (signal.aborted) return
      revokeVerification()
      loadError.value = 'The incident and forecast could not be confirmed in time.'
      controller.abort()
      if (refreshRequest === controller) {
        refreshRequest = undefined
        loading.value = false
      }
    }, 8000)
    let foundIncident = false
    let recalculate = false
    try {
      const current = await api.incident(id, signal)
      if (signal.aborted) return
      if (current?.incident_id !== id || !/^[A-Za-z0-9_-]+$/.test(current.scenario_id ?? '')
        || (incident.value && incident.value.scenario_id !== current.scenario_id)
        || (current.status === 'created' ? current.forecast_id !== null
          : current.status !== 'active' || typeof current.forecast_id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(current.forecast_id))) {
        throw new ApiError('Could not verify the incident for this link.')
      }
      foundIncident = true
      incident.value = current
      if (current.forecast_id !== action.value.forecastId) {
        cancelRoute()
        forecast.value = undefined
        offset.value = 0
        verifiedAt.value = ''
        dispatch({ type: 'forecast_changed', forecastId: current.forecast_id })
      }

      if (scenario.value?.scenario_id !== current.scenario_id) {
        scenario.value = undefined
        const detail = await api.scenario(current.scenario_id, signal)
        if (signal.aborted) return
        if (detail.scenario_id !== current.scenario_id) throw new ApiError('Could not verify the scenario for this incident.')
        scenario.value = detail
        start.value = detail.demonstration_start_positions[0]?.id ?? ''
      }
      if (current.forecast_id) {
        const identity = { ...current, forecast_id: current.forecast_id }
        if (forecast.value) {
          await confirmPublishedForecast(identity, signal)
        } else {
          const data = await loadForecastData(identity, signal)
          if (signal.aborted) return
          if (data.manifest.scenario_type !== scenario.value?.scenario_type) throw new ApiError('Could not verify the forecast scenario type.')
          recalculate = submitted
          const manifest = data.manifest
          forecast.value = data
          if (!departure.value && !currentScenario.value) {
            // Replays (historical and synthetic) depart at the forecast reference time, the same clock the operator's
            // route comparison and Road Clock use, so both interfaces describe the same moment. Only the offline mock
            // keeps +5 min because its canned route outcomes are keyed to 12:05 UTC.
            const initialOffset = mockMode ? Math.min(300, manifest.forecast_horizon_s) : 0
            departure.value = utcInput(atOffset(manifest.forecast_reference_time, initialOffset))
            if (!mockMode && manifest.scenario_id === 'scenario_demo_01'
              && destinations.value.some(({ destination_id }) => destination_id === 'destination_demo_01')) {
              destination.value = 'destination_demo_01'
            }
          }
          if (destination.value && !destinations.value.some((item) => item.destination_id === destination.value)) {
            destination.value = ''
            recalculate = false
          }
        }
        if (signal.aborted) return
        dispatch({ type: 'forecast_confirmed', forecastId: current.forecast_id })
        verifiedAt.value = new Date().toISOString()
      }
      checkForecastWindow()
      dispatch({ type: 'connection_changed', connected: true })
      recalculate ||= (reconnecting || verificationWasLost) && submitted
    } catch (error) {
      if (signal.aborted) return
      if (!foundIncident && error instanceof ApiError && (error.code === 'incident_not_found' || error.status === 404)) {
        const { needsAssistance } = action.value
        reset()
        if (needsAssistance) dispatch({ type: 'assistance_changed', needed: true })
        loadError.value = 'Incident not found. Open a current link from the Operator Dashboard.'
      } else {
        if (isConnectionError(error)) markDisconnected()
        else revokeVerification()
        loadError.value = describeError(error)
      }
    } finally {
      window.clearTimeout(timeout)
      if (refreshRequest === controller) {
        refreshRequest = undefined
        loading.value = false
      }
    }
    if (!signal.aborted && !loadError.value && recalculate && !currentScenario.value) void calculate()
  }

  // Switches between the already verified alternatives; not while an evacuation is under way.
  function selectTravelMode(mode: TravelMode) {
    const options = routeOptions.value
    if (!options || !modeSupported(options[mode]) || action.value.progress !== 'idle' || mode === travelMode.value) return
    travelMode.value = mode
    dispatch({ type: 'route_resolved', route: options[mode] })
  }

  function confirmManual(longitude: number, latitude: number) {
    if (syntheticScenario.value) return
    if (!validPosition([longitude, latitude])) {
      locationError.value = 'Enter valid longitude and latitude values.'
      return
    }
    locationError.value = ''
    manualPosition.value = { type: 'Point', coordinates: [longitude, latitude] }
    start.value = 'manual'
  }

  function offline() {
    refreshRequest?.abort()
    refreshRequest = undefined
    loading.value = false
    markDisconnected()
  }

  function refreshVisible() {
    if (document.visibilityState !== 'visible') return
    checkForecastWindow()
    if (incident.value) void refresh()
  }

  watch(incidentId, () => {
    reset()
    if (!navigator.onLine) markDisconnected()
    void refresh()
  }, { immediate: true, flush: 'sync' })
  watch([start, departure, destination, point], () => {
    submitted = false
    cancelRoute()
    dispatch({ type: 'route_request_changed' })
  }, { flush: 'sync' })
  watch(forecast, scheduleExpiry, { flush: 'sync' })
  onMounted(() => {
    window.addEventListener('online', refresh)
    window.addEventListener('offline', offline)
    window.addEventListener('focus', refreshVisible)
    document.addEventListener('visibilitychange', refreshVisible)
    windowTimer = window.setInterval(refreshVisible, 10000)
  })
  onBeforeUnmount(() => {
    window.clearInterval(windowTimer)
    window.clearTimeout(expiryTimer)
    window.removeEventListener('online', refresh)
    window.removeEventListener('offline', offline)
    window.removeEventListener('focus', refreshVisible)
    document.removeEventListener('visibilitychange', refreshVisible)
    reset()
  })

  return {
    incident, scenario, forecast, offset, routeDeparture, routeOrigin, verifiedAt, origins, start, departure, destination, destinations,
    currentScenario, syntheticScenario, manualPosition, locating, locationError, canLocate, point, route, loading, routing,
    loadError, routeError, state, action, dispatch, refresh, calculate, confirmManual, routeOptions, travelMode, selectTravelMode,
  }
}
