<script setup lang="ts">
import LanguageSwitch from '../shared/LanguageSwitch.vue'
import { language, tr } from '../shared/locale'
import { computed, defineAsyncComponent, defineComponent, h, ref, toRef, useTemplateRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import ModeStatus from '../shared/ModeStatus.vue'
import StatusMessage from '../shared/StatusMessage.vue'
import { mockMode } from '../shared/mode'
import { formatUtc } from '../shared/time'
import { guidance } from './action/presentation'
import { parseIncidentId, resolveConfiguredDemo, type ConfiguredDemo } from './demoIncident'
import { demoCopy } from './locationCopy'
import { useCitizen } from './useCitizen'

const ForecastMap = defineAsyncComponent({
  loader: () => import('../map/ForecastMap.vue'),
  errorComponent: defineComponent({
    render: () => h('p', { role: 'status' }, tr('The map could not be loaded. Text instructions remain available.')),
  }),
})
const ForecastDetails = defineAsyncComponent(() => import('../map/ForecastDetails.vue'))
const navigation = useRoute()
const props = withDefaults(defineProps<{ demonstration?: boolean }>(), { demonstration: false })
const configuredDemo = ref<ConfiguredDemo>()
const resolvingDemo = ref(false)
watch([() => props.demonstration, () => navigation.query.incident_id], async ([demo, requested], _, onCleanup) => {
  configuredDemo.value = undefined
  resolvingDemo.value = demo && requested === undefined
  if (!resolvingDemo.value) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const result = await resolveConfiguredDemo(controller.signal)
    if (!controller.signal.aborted) configuredDemo.value = result
  } catch {
    // An unavailable configuration leaves the explicit demo fallback visible.
  } finally {
    if (!controller.signal.aborted) resolvingDemo.value = false
  }
}, { immediate: true })
const incidentId = computed(() => {
  const requested = navigation.query.incident_id
  return props.demonstration && requested === undefined ? configuredDemo.value?.incidentId ?? '' : parseIncidentId(requested)
})
const demoRoutesUnavailable = computed(() => props.demonstration && navigation.query.incident_id === undefined
  && configuredDemo.value?.routeDataAvailable === false)
const demoAlert = computed(() => mockMode && Boolean(incidentId.value) && navigation.query.demo_alert === '1')
const linkError = computed(() => {
  if (incidentId.value || resolvingDemo.value) return ''
  if (props.demonstration && navigation.query.incident_id === undefined) return demoCopy.noIncident
  return navigation.query.incident_id === undefined
    ? 'This link is missing an incident ID. Open the Citizen Interface from the Operator Dashboard.'
    : 'This link has an invalid incident ID. Open a current link from the Operator Dashboard.'
})
const {
  incident, scenario, forecast, offset, routeDeparture, verifiedAt, origins, start, departure, destination, destinations,
  currentScenario, syntheticScenario, manualPosition, locating, locationError, canLocate, point, route, loading, routing,
  loadError, routeError, state, action, dispatch, refresh, calculate, confirmManual,
} = useCitizen(incidentId, demoAlert, toRef(props, 'demonstration'))
const localTime = (value: string) => new Date(value).toLocaleTimeString(language.value, { hour: 'numeric', minute: '2-digit' })
const routeRoadOffset = computed(() => forecast.value && routeDeparture.value
  ? (Date.parse(routeDeparture.value) - Date.parse(forecast.value.manifest.forecast_reference_time)) / 1000 : undefined)
const title = useTemplateRef('title')
const longitude = ref<number | ''>('')
const latitude = ref<number | ''>('')
const simulatedHelp = ref(false)
const trainingScenario = computed(() => props.demonstration || mockMode || syntheticScenario.value)
const routeFound = computed(() => {
  if (state.value !== 'route_available' && state.value !== 'evacuating') return undefined
  return route.value?.status === 'route_found' ? route.value : undefined
})
const visibleForecast = computed(() => action.value.forecastReady && action.value.connected && !action.value.stale ? forecast.value : undefined)
const showMap = computed(() => Boolean(incident.value && (props.demonstration ? visibleForecast.value : scenario.value || visibleForecast.value)
  && state.value !== 'assistance_required' && state.value !== 'alert_received'))
const needsRouteInputs = computed(() =>
  !demoRoutesUnavailable.value && action.value.forecastReady && Boolean(forecast.value)
  && ['location_required', 'route_invalidated', 'no_route', 'insufficient_data'].includes(state.value),
)
const canRequestRoute = computed(() => currentScenario.value ? canLocate : Boolean(point.value && departure.value))
const copy = computed(() => {
  if (state.value === 'assistance_required') return trainingScenario.value
    ? { title: 'Practice requesting help', description: 'This training action simulates a call to 112.' }
    : guidance.assistance_required
  if (linkError.value) return { title: props.demonstration ? demoCopy.unavailable : 'Open an incident link', description: '' }
  if (resolvingDemo.value) return { title: 'Checking demonstration availability', description: '' }
  if (action.value.officialInstruction) return { title: 'Follow the official instruction', description: action.value.officialInstruction }
  if (state.value === 'route_available' && routeFound.value) {
    return { ...guidance.route_available, title: tr('Route to {destination}', { destination: routeFound.value.destination.name }) }
  }
  if (state.value === 'forecast_unavailable') {
    if (loading.value) return { title: 'Checking incident details', description: '' }
    if (loadError.value) return { title: props.demonstration ? demoCopy.unavailable : 'Could not load incident details', description: '' }
    if (props.demonstration && incident.value?.forecast_id === null) return { title: demoCopy.unavailable, description: demoCopy.noForecast }
    if (incident.value?.forecast_id) return { title: 'Forecast data is unavailable', description: 'Refresh to check the published data.' }
  }
  if (state.value === 'location_required' && currentScenario.value) {
    return { title: 'Confirm your current location', description: 'We use a fresh location to check an experimental driving route.' }
  }
  if (demoRoutesUnavailable.value && visibleForecast.value) return { title: 'Training forecast', description: '' }
  return guidance[state.value]
})

function routeWarning(warning: string) {
  const margin = /^The configured (\d+(?:\.\d+)?) s temporal margin is a demonstration assumption without empirical validation\.$/.exec(warning)
  return margin?.[1] ? tr('The configured {seconds} s temporal margin is a demonstration assumption without empirical validation.',
    { seconds: margin[1] }) : tr(warning)
}

function openHelp() {
  simulatedHelp.value = false
  dispatch({ type: 'assistance_changed', needed: true })
}

const autoDemoReady = computed(() => trainingScenario.value && !currentScenario.value && state.value === 'location_required'
  && needsRouteInputs.value && canRequestRoute.value && !loading.value)
let autoDemoStarted = false
watch([incidentId, autoDemoReady], ([id, ready], [previousId]) => {
  if (id !== previousId) autoDemoStarted = false
  if (id && ready && !autoDemoStarted) {
    autoDemoStarted = true
    void calculate()
  }
}, { immediate: true })
watch(state, () => title.value?.focus({ preventScroll: true }), { flush: 'post' })
</script>

<template>
  <div class="citizen-calm citizen-calm--app" :class="{ 'citizen-calm--demo': mockMode }">
    <header class="calm-header">
      <div class="calm-brand">
        <strong>WHICH WAY</strong>
        <small v-if="trainingScenario">{{ tr('Training scenario') }}</small>
      </div>
      <div class="calm-header-actions">
        <LanguageSwitch />
        <button type="button" @click="openHelp">{{ tr('Emergency help') }}</button>
      </div>
    </header>
    <ModeStatus v-if="mockMode">
      <RouterLink v-if="incidentId" :to="{ name: 'demo-alert', query: { incident_id: incidentId } }">{{ tr('Simulated alert') }}</RouterLink>
      <a href="/operator">{{ tr('Operator Dashboard') }}</a>
      <div id="citizen-demo-options" />
    </ModeStatus>
    <main class="calm-main" :class="{ 'calm-main--navigation': showMap, 'calm-main--route': routeFound }">
      <section class="calm-card calm-action-card" :data-action-state="state" aria-labelledby="citizen-title">
        <div class="calm-action-content">
          <p v-if="routeFound && forecast" class="calm-hazard-label"><span aria-hidden="true">⚠</span> {{ tr('Wildfire forecast') }}</p>
          <h1 id="citizen-title" ref="title" tabindex="-1">{{ tr(copy.title) }}</h1>
          <p v-if="demonstration" class="calm-training">{{ tr('Training data') }}</p>
          <p v-if="copy.description">{{ tr(copy.description) }}</p>
          <p v-if="demoRoutesUnavailable" role="status">{{ tr(demoCopy.noRoutes) }}</p>

          <template v-if="state === 'assistance_required'">
            <button v-if="trainingScenario" class="calm-primary" type="button" @click="simulatedHelp = true">{{ tr('Simulate calling 112') }}</button>
            <a v-else-if="!incidentId || scenario" class="calm-primary" href="tel:112">{{ tr('Call 112 in Ukraine') }}</a>
            <p v-else>{{ tr('Emergency number in Ukraine · 112. The scenario is awaiting confirmation.') }}</p>
            <p v-if="simulatedHelp" role="status">{{ tr('Simulation only. No call was made.') }}</p>
            <button type="button" @click="dispatch({ type: 'assistance_changed', needed: false })">{{ tr('Return to incident') }}</button>
          </template>

          <template v-else-if="state === 'alert_received' && !linkError">
            <strong v-if="action.demoAlert && !action.officialInstruction" class="demo-label">{{ tr('Simulated emergency alert') }}</strong>
            <button v-if="action.demoAlert && !action.officialInstruction" class="calm-primary" type="button"
              @click="dispatch({ type: 'demo_alert_acknowledged' })">{{ tr('View incident instructions') }}</button>
          </template>

          <template v-else>
            <StatusMessage :loading="resolvingDemo || (loading && !forecast)" :error="linkError || loadError" />
            <RouterLink v-if="demonstration" to="/">{{ tr(demoCopy.home) }}</RouterLink>

            <template v-if="routeFound">
              <dl class="calm-route">
                <div><dt>{{ tr('Driving time') }}</dt><dd>{{ tr('{minutes} min {seconds} s', { minutes: Math.floor(routeFound.duration_s / 60), seconds: routeFound.duration_s % 60 }) }}</dd></div>
                <div><dt>{{ tr('Estimated arrival') }}</dt><dd>{{ tr('{time} local', { time: localTime(routeFound.estimated_arrival_time) }) }}</dd></div>
              </dl>
              <ul v-if="routeFound.warnings.length" class="compact-list calm-warnings">
                <li v-for="warning in routeFound.warnings" :key="warning">{{ routeWarning(warning) }}</li>
              </ul>
              <details v-if="routeDeparture" class="calm-details">
                <summary>{{ tr('Route and forecast details') }}</summary>
                <p>{{ tr('Destination') }} · {{ routeFound.destination.name }} · {{ routeFound.destination.verification_status.replaceAll('_', ' ') }}</p>
                <p>{{ tr('Departure used for this calculation') }} · {{ formatUtc(routeDeparture) }}</p>
                <p>{{ tr('Estimated arrival') }} · {{ formatUtc(routeFound.estimated_arrival_time) }}</p>
                <p>{{ tr('Map orientation uses the initial route segment. The marker shows the route’s starting point.') }}</p>
                <p v-if="forecast">{{ tr('Forecast version') }} <code>{{ forecast.manifest.forecast_id }}</code> · {{ forecast.manifest.scenario_type }}
                  · {{ tr('created') }} {{ formatUtc(forecast.manifest.created_at) }} · {{ tr('confirmed') }} {{ formatUtc(verifiedAt) }}</p>
                <ul v-if="forecast" class="compact-list">
                  <li v-for="source in forecast.manifest.sources" :key="source.source_id">
                    {{ source.name }} · {{ source.provenance }} · {{ tr('observed') }} {{ formatUtc(source.observed_at) }}
                  </li>
                </ul>
              </details>
            </template>

            <template v-if="needsRouteInputs">
              <p v-if="route && route.status !== 'route_found'">{{ tr(route.reason) }}</p>
              <ul v-if="route && route.status !== 'route_found' && route.warnings.length" class="compact-list">
                <li v-for="warning in route.warnings" :key="warning">{{ routeWarning(warning) }}</li>
              </ul>
            </template>
            <Teleport v-if="!demoRoutesUnavailable && !currentScenario && (trainingScenario ? Boolean(forecast) : needsRouteInputs)"
              to="#citizen-demo-options" :disabled="!mockMode">
              <details class="calm-details">
                <summary>{{ tr('Demo and advanced route options') }}</summary>
                <div class="calm-fields">
                <label class="field">{{ tr('Starting position') }}
                  <select v-model="start" required>
                    <option value="" disabled>{{ tr('Select a starting position') }}</option>
                    <option v-for="origin in origins" :key="origin.id" :value="origin.id">{{ origin.name }} · synthetic</option>
                    <option v-if="!trainingScenario && manualPosition" value="manual">{{ tr('Manually entered coordinates') }}</option>
                  </select>
                </label>
                <label class="field">{{ tr('Departure time (UTC)') }}
                  <input v-model="departure" type="datetime-local" step="1" required />
                </label>
                <small v-if="mockMode">{{ tr('Test departures · 12:05 route found · 12:15 no route · 12:35 insufficient data (UTC).') }}</small>
                <label class="field">{{ tr('Evacuation point') }}
                  <select v-model="destination">
                    <option value="">{{ tr('Let the backend choose') }}</option>
                    <option v-for="item in destinations" :key="item.destination_id" :value="item.destination_id">
                      {{ item.name }} · {{ item.verification_status.replaceAll('_', ' ') }}
                    </option>
                  </select>
                </label>
                </div>
                <form v-if="!trainingScenario" class="calm-fields" @submit.prevent="confirmManual(Number(longitude), Number(latitude))">
                  <label class="field">{{ tr('Longitude') }} <input v-model.number="longitude" type="number" min="-180" max="180" step="any" required /></label>
                  <label class="field">{{ tr('Latitude') }} <input v-model.number="latitude" type="number" min="-90" max="90" step="any" required /></label>
                  <button type="submit">{{ tr('Confirm coordinates') }}</button>
                </form>
                <StatusMessage :error="locationError" />
              </details>
            </Teleport>
            <template v-if="needsRouteInputs">
              <p v-if="currentScenario"><small>{{ tr(canLocate
                ? 'Your browser requests location permission. Each route check uses a new position.'
                : 'Location is unavailable here. Open this page in a secure browser to request a route.') }}</small></p>
              <button class="calm-primary" type="button" :disabled="routing || loading || !canRequestRoute" @click="calculate">
                {{ tr(locating ? 'Confirming location…' : currentScenario ? 'Use my location and check route' : 'Find driving route') }}
              </button>
              <p><small>{{ tr('Driving only. Follow official instructions from emergency services.') }}</small></p>
            </template>
            <StatusMessage :loading="routing" :error="routeError" />

            <button v-if="incidentId && !routeFound && !needsRouteInputs && state !== 'arrived'" class="calm-primary"
              type="button" :disabled="loading" @click="refresh">{{ tr(loadError ? 'Retry incident' : 'Refresh incident') }}</button>
          </template>
          <p v-if="routeFound && verifiedAt" class="calm-freshness">{{ tr('Experimental model · checked {time}', { time: localTime(verifiedAt) }) }}</p>
          <details v-if="visibleForecast" class="calm-details calm-map-details">
            <summary>{{ tr('Forecast layers and times') }}</summary>
            <ForecastDetails v-model="offset" :data="visibleForecast" :lock-frame="Boolean(routeFound)" />
          </details>

          <details v-if="incident" class="calm-details">
            <summary>{{ tr('Incident details') }}</summary>
            <p>{{ tr('Incident') }} <code>{{ incident.incident_id }}</code> · {{ incident.status }}</p>
            <p v-if="scenario">{{ scenario.name }}</p>
            <template v-if="scenario && !forecast">
              <h2>{{ tr('Demonstration starting positions') }}</h2>
              <ul v-if="origins.length" class="compact-list">
                <li v-for="origin in origins" :key="origin.id">
                  {{ origin.name }} · {{ origin.provenance }}<br />
                  <small>{{ tr('Longitude') }} {{ origin.position.coordinates[0] }}°, {{ tr('Latitude') }} {{ origin.position.coordinates[1] }}°</small>
                </li>
              </ul>
              <p v-else>{{ tr('No demonstration starting positions available.') }}</p>
            </template>
          </details>
          <div v-if="!mockMode" class="calm-meta"><ModeStatus @retry="refresh" /></div>
        </div>
        <div v-if="routeFound" class="calm-route-actions">
          <button v-if="state === 'route_available'" class="calm-primary" type="button"
            @click="dispatch({ type: 'evacuation_started' })">{{ tr('Show route guidance') }}</button>
          <button v-else class="calm-primary" type="button"
            @click="dispatch({ type: 'arrival_confirmed' })">{{ tr('Confirm arrival') }}</button>
        </div>
      </section>

      <section v-if="showMap" id="citizen-map" class="calm-map-panel" :aria-label="tr('Evacuation map and forecast')">
        <ForecastMap class="calm-map" :label="tr('Evacuation map')" :data="visibleForecast" :bounds="scenario?.bounds"
          :offset="offset" :road-offset="routeRoadOffset" :route="routeFound?.geometry" :destination="routeFound?.destination" navigation />
      </section>
    </main>
    <footer>{{ tr('Experimental decision-support prototype. Follow official instructions from emergency services.') }}</footer>
  </div>
</template>

<style scoped src="./calm.css"></style>
