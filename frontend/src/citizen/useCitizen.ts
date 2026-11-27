import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Ref } from 'vue'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import type { Incident, Point, RouteResult, ScenarioDetail } from '../api/types'
import { forecastDestinations, loadForecastData, type ForecastData } from '../map/artifacts'
import { mockMode } from '../shared/mode'
import { atOffset, fromUtcInput, utcInput } from '../shared/time'

export function useCitizen(incidentId: Ref<string>) {
  const incident = ref<Incident>()
  const scenario = ref<ScenarioDetail>()
  const forecast = shallowRef<ForecastData>()
  const offset = ref(0)
  const start = ref('')
  const departure = ref('')
  const destination = ref('')
  const location = ref<Point>()
  const locating = ref(false)
  const locationError = ref('')
  const route = shallowRef<RouteResult>()
  const loading = ref(false)
  const routing = ref(false)
  const loadError = ref('')
  const routeError = ref('')
  let refreshRequest: AbortController | undefined
  let routeRequest: AbortController | undefined
  let windowTimer = 0
  let locationAttempt = 0
  let submitted = false

  const destinations = computed(() => forecastDestinations(forecast.value))
  const origins = computed(() => scenario.value?.demonstration_start_positions ?? [])
  const point = computed(() => start.value === 'location' ? location.value
    : origins.value.find(({ id }) => id === start.value)?.position)
  const canLocate = !mockMode && window.isSecureContext && Boolean(navigator.geolocation)

  function clearRoute() {
    routeRequest?.abort()
    route.value = undefined
    routeError.value = ''
    routing.value = false
  }

  function reset() {
    refreshRequest?.abort()
    refreshRequest = undefined
    submitted = false
    clearRoute()
    locationAttempt++
    location.value = undefined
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

  async function calculate() {
    const current = forecast.value?.manifest
    const origin = point.value
    if (!current || !origin || !departure.value) return
    clearRoute()
    submitted = true
    const controller = routeRequest = new AbortController()
    routing.value = true
    try {
      const result = await api.route({
        incident_id: current.incident_id, forecast_id: current.forecast_id,
        origin, departure_time: fromUtcInput(departure.value), travel_mode: 'driving',
        ...(destination.value && { destination_id: destination.value }),
      }, controller.signal)
      if (controller.signal.aborted) return
      if (result.forecast_id !== current.forecast_id) throw new ApiError('Route response belongs to a different forecast.')
      route.value = result
    } catch (error) {
      if (!controller.signal.aborted) routeError.value = describeError(error)
    } finally {
      if (routeRequest === controller) routing.value = false
    }
  }

  async function refresh() {
    if (!incidentId.value || refreshRequest) return
    const id = incidentId.value
    const controller = refreshRequest = new AbortController()
    const { signal } = controller
    loading.value = true
    loadError.value = ''
    let foundIncident = false
    try {
      const current = await api.incident(id, signal)
      if (signal.aborted) return
      if (current.incident_id !== id) throw new ApiError('Could not verify the incident for this link.')
      foundIncident = true
      incident.value = current

      const changed = current.forecast_id !== (forecast.value?.manifest.forecast_id ?? null)
      if (changed) {
        clearRoute()
        forecast.value = undefined
        offset.value = 0
      }
      if (scenario.value?.scenario_id !== current.scenario_id) {
        const detail = await api.scenario(current.scenario_id, signal)
        if (signal.aborted) return
        if (detail.scenario_id !== current.scenario_id) throw new ApiError('Could not verify the scenario for this incident.')
        scenario.value = detail
        start.value = detail.demonstration_start_positions[0]?.id ?? ''
      }
      if (!current.forecast_id || !changed) return

      const data = await loadForecastData({ ...current, forecast_id: current.forecast_id }, signal)
      if (signal.aborted) return
      const shouldRecalculate = submitted
      const manifest = data.manifest
      forecast.value = data
      if (!departure.value) {
        const time = manifest.scenario_type === 'current' ? new Date().toISOString()
          : atOffset(manifest.forecast_reference_time, Math.min(300, manifest.forecast_horizon_s))
        departure.value = utcInput(time)
      }
      if (destination.value && !destinations.value.some((item) => item.destination_id === destination.value)) {
        destination.value = ''
      }
      if (shouldRecalculate) void calculate()
    } catch (error) {
      if (signal.aborted) return
      if (!foundIncident && error instanceof ApiError && (error.code === 'incident_not_found' || error.status === 404)) {
        reset()
        loadError.value = 'Incident not found. Open a current link from the Operator Dashboard.'
      } else {
        loadError.value = describeError(error)
      }
    } finally {
      if (refreshRequest === controller) {
        refreshRequest = undefined
        loading.value = false
      }
    }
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

  function refreshVisible() {
    if (incident.value && document.visibilityState === 'visible') void refresh()
  }

  watch(incidentId, () => { reset(); void refresh() }, { immediate: true, flush: 'sync' })
  watch([start, departure, destination, point], () => { submitted = false; clearRoute() }, { flush: 'sync' })
  onMounted(() => {
    window.addEventListener('focus', refreshVisible)
    document.addEventListener('visibilitychange', refreshVisible)
    windowTimer = window.setInterval(refreshVisible, 10000)
  })
  onBeforeUnmount(() => {
    window.clearInterval(windowTimer)
    window.removeEventListener('focus', refreshVisible)
    document.removeEventListener('visibilitychange', refreshVisible)
    reset()
  })

  return {
    incident, scenario, forecast, offset, origins, start, departure, destination, destinations,
    location, locating, locationError, canLocate, point, route, loading, routing, loadError, routeError,
    refresh, calculate, locate,
  }
}
