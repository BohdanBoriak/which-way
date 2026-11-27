import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Ref } from 'vue'
import { ApiError, describeError, isConnectionError } from '../api/client'
import { api } from '../api/operations'
import type { Incident, Point, ScenarioDetail } from '../api/types'
import { forecastDestinations, loadForecastData, type ForecastData } from '../map/artifacts'
import { mockMode } from '../shared/mode'
import { atOffset, fromUtcInput, utcInput } from '../shared/time'
import { actionState, initialAction, transition, type ActionEvent } from './action/engine'

export function useCitizen(incidentId: Ref<string>, demoAlert = ref(false)) {
  const incident = ref<Incident>()
  const scenario = ref<ScenarioDetail>()
  const forecast = shallowRef<ForecastData>()
  const offset = ref(0)
  const start = ref('')
  const departure = ref('')
  const destination = ref('')
  const location = ref<Point>()
  const manualPosition = ref<Point>()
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
  let locationAttempt = 0
  let submitted = false

  const state = computed(() => actionState(action.value))
  const route = computed(() => action.value.route ?? undefined)
  const destinations = computed(() => forecastDestinations(forecast.value))
  const origins = computed(() => scenario.value?.demonstration_start_positions ?? [])
  const point = computed(() => {
    if (start.value === 'location') return location.value
    if (start.value === 'manual') return manualPosition.value
    return origins.value.find(({ id }) => id === start.value)?.position
  })
  const canLocate = !mockMode && window.isSecureContext && Boolean(navigator.geolocation)

  function dispatch(event: ActionEvent) {
    action.value = transition(action.value, event)
    if (event.type === 'arrival_confirmed' && action.value.progress === 'arrived') submitted = false
  }

  function cancelRoute() {
    routeRequest?.abort()
    routeError.value = ''
    routing.value = false
  }

  function markDisconnected() {
    cancelRoute()
    dispatch({ type: 'connection_changed', connected: false })
  }

  function reset() {
    refreshRequest?.abort()
    refreshRequest = undefined
    submitted = false
    cancelRoute()
    action.value = initialAction
    locationAttempt++
    location.value = undefined
    manualPosition.value = undefined
    locationError.value = ''
    locating.value = false
    incident.value = undefined
    scenario.value = undefined
    forecast.value = undefined
    offset.value = 0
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
    const origin = point.value
    if (!current || !origin || !departure.value || loading.value || !action.value.connected
      || action.value.stale || action.value.officialInstruction || action.value.progress === 'arrived') return
    cancelRoute()
    dispatch({ type: 'route_request_changed' })
    submitted = true
    const controller = routeRequest = new AbortController()
    routing.value = true
    try {
      const result = await api.route({
        incident_id: current.incident_id, forecast_id: current.forecast_id,
        origin, departure_time: fromUtcInput(departure.value), travel_mode: 'driving',
        ...(destination.value && { destination_id: destination.value }),
      }, controller.signal)
      checkForecastWindow()
      if (controller.signal.aborted) return
      if (result.forecast_id !== current.forecast_id) throw new ApiError('Route response belongs to a different forecast.')
      dispatch({ type: 'route_resolved', route: result })
    } catch (error) {
      if (!controller.signal.aborted) {
        if (isConnectionError(error)) markDisconnected()
        routeError.value = describeError(error)
      }
    } finally {
      if (routeRequest === controller) routing.value = false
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
    loading.value = true
    loadError.value = ''
    let foundIncident = false
    let recalculate = false
    try {
      const current = await api.incident(id, signal)
      if (signal.aborted) return
      if (current.incident_id !== id) throw new ApiError('Could not verify the incident for this link.')
      foundIncident = true
      incident.value = current
      if (current.forecast_id !== action.value.forecastId) {
        cancelRoute()
        forecast.value = undefined
        offset.value = 0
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
      if (current.forecast_id && !forecast.value) {
        const data = await loadForecastData({ ...current, forecast_id: current.forecast_id }, signal)
        if (signal.aborted) return
        recalculate = submitted
        const manifest = data.manifest
        forecast.value = data
        if (!departure.value) {
          const time = manifest.scenario_type === 'current' ? new Date().toISOString()
            : atOffset(manifest.forecast_reference_time, Math.min(300, manifest.forecast_horizon_s))
          departure.value = utcInput(time)
        }
        if (destination.value && !destinations.value.some((item) => item.destination_id === destination.value)) {
          destination.value = ''
          recalculate = false
        }
        dispatch({ type: 'forecast_confirmed', forecastId: current.forecast_id })
      }
      checkForecastWindow()
      dispatch({ type: 'connection_changed', connected: true })
      recalculate ||= reconnecting && submitted
    } catch (error) {
      if (signal.aborted) return
      if (!foundIncident && error instanceof ApiError && (error.code === 'incident_not_found' || error.status === 404)) {
        const { demoAlert: alertOpen, needsAssistance } = action.value
        reset()
        if (alertOpen) dispatch({ type: 'demo_alert_opened' })
        if (needsAssistance) dispatch({ type: 'assistance_changed', needed: true })
        loadError.value = 'Incident not found. Open a current link from the Operator Dashboard.'
      } else {
        if (isConnectionError(error)) markDisconnected()
        loadError.value = describeError(error)
      }
    } finally {
      if (refreshRequest === controller) {
        refreshRequest = undefined
        loading.value = false
      }
    }
    if (!signal.aborted && !loadError.value && recalculate) void calculate()
  }

  function confirmManual(longitude: number, latitude: number) {
    locationAttempt++
    locating.value = false
    if (!Number.isFinite(longitude) || !Number.isFinite(latitude) || Math.abs(longitude) > 180 || Math.abs(latitude) > 90) {
      locationError.value = 'Enter valid longitude and latitude values.'
      return
    }
    locationError.value = ''
    manualPosition.value = { type: 'Point', coordinates: [longitude, latitude] }
    start.value = 'manual'
  }

  function locate() {
    if (!canLocate || locating.value) return
    locationError.value = ''
    locating.value = true
    const attempt = ++locationAttempt
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        if (attempt !== locationAttempt) return
        locating.value = false
        location.value = { type: 'Point', coordinates: [coords.longitude, coords.latitude] }
        start.value = 'location'
      },
      ({ code }) => {
        if (attempt !== locationAttempt) return
        locating.value = false
        locationError.value = code === 1 ? 'Location permission was declined.' : 'Your location could not be obtained.'
      },
      { timeout: 10000 },
    )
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

  watch([incidentId, demoAlert], () => {
    reset()
    if (demoAlert.value) dispatch({ type: 'demo_alert_opened' })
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
    incident, scenario, forecast, offset, origins, start, departure, destination, destinations,
    location, manualPosition, locating, locationError, canLocate, point, route, loading, routing,
    loadError, routeError, state, action, dispatch, refresh, calculate, locate, confirmManual,
  }
}
