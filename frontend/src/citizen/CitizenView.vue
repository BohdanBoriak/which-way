<script setup lang="ts">
import LanguageSwitch from '../shared/LanguageSwitch.vue'
import { language, tr } from '../shared/locale'
import { computed, defineAsyncComponent, defineComponent, h, nextTick, ref, toRef, useTemplateRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useQueryStart } from './queryStart'
import type { Destination, LineString, Position } from '../api/types'
import ModeStatus from '../shared/ModeStatus.vue'
import MapDialog from '../shared/MapDialog.vue'
import ScenarioNotice from '../shared/ScenarioNotice.vue'
import ScenarioProvenance from '../shared/ScenarioProvenance.vue'
import CitizenRouteCard from './CitizenRouteCard.vue'
import StatusMessage from '../shared/StatusMessage.vue'
import { mockMode } from '../shared/mode'
import { formatUtc, formatUtcShort } from '../shared/time'
import { guidance } from './action/presentation'
import { discoverDemo, parseIncidentId } from './demoIncident'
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
const discoveredDemo = ref<Awaited<ReturnType<typeof discoverDemo>>>()
const resolvingDemo = ref(false)
const demoRetry = ref(0)
watch([() => props.demonstration, () => navigation.query.incident_id, demoRetry], async ([demo, requested], _, onCleanup) => {
  discoveredDemo.value = undefined
  resolvingDemo.value = demo && requested === undefined
  if (!resolvingDemo.value) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const result = await discoverDemo(controller.signal)
    if (!controller.signal.aborted) discoveredDemo.value = result
  } catch {
    // Keep the unavailable state and allow discovery to be retried.
  } finally {
    if (!controller.signal.aborted) resolvingDemo.value = false
  }
}, { immediate: true })
const incidentId = computed(() => {
  const requested = navigation.query.incident_id
  return props.demonstration && requested === undefined ? discoveredDemo.value?.incidentId ?? '' : parseIncidentId(requested)
})
const demoAlert = computed(() => mockMode && Boolean(incidentId.value) && navigation.query.demo_alert === '1')
const linkError = computed(() => {
  if (incidentId.value || resolvingDemo.value) return ''
  if (props.demonstration && navigation.query.incident_id === undefined) return demoCopy.noIncident
  return navigation.query.incident_id === undefined
    ? 'This link is missing an incident ID. Open the Citizen Interface from the Operator Dashboard.'
    : 'This link has an invalid incident ID. Open a current link from the Operator Dashboard.'
})
const {
  incident, scenario, forecast, offset, routeDeparture, routeOrigin, verifiedAt, origins, start, departure, destination, destinations,
  currentScenario, syntheticScenario, manualPosition, locating, locationError, canLocate, point, route, loading, routing,
  loadError, routeError, state, action, dispatch, refresh, calculate, confirmManual,
} = useCitizen(incidentId, demoAlert, toRef(props, 'demonstration'))
useQueryStart({ query: () => navigation.query, incidentId, currentScenario, forecastReady: () => Boolean(forecast.value && verifiedAt.value), confirmManual, calculate })
const localTime = (value: string) => new Date(value).toLocaleTimeString(language.value, { hour: 'numeric', minute: '2-digit' })
// Live incidents show the viewer's local clock. Replays show date and time in UTC, labelled, so a 2020 replay does not
// look like "today, 10:16 PM" and matches the UTC times in the details and the Operator Dashboard.
const arrivalTime = (value: string) => currentScenario.value ? localTime(value)
  : formatUtcShort(value, language.value === 'uk' ? 'uk-UA' : 'en-GB')
const routeRoadOffset = computed(() => forecast.value && routeDeparture.value
  ? (Date.parse(routeDeparture.value) - Date.parse(forecast.value.manifest.forecast_reference_time)) / 1000 : undefined)
const title = useTemplateRef('title')
const longitude = ref<number | ''>('')
const latitude = ref<number | ''>('')
const editingStart = ref(false)
const selectingStart = ref(false)
const mapReady = ref(false)
const routeCard = useTemplateRef('route-card')
const showingSteps = ref(false)
const arrivedDestination = ref<Destination>()
const routeDetails = useTemplateRef('route-details')
const incidentDetails = useTemplateRef('incident-details')
const startDialog = useTemplateRef('start-dialog')
const chooseStart = useTemplateRef('choose-start')
const trainingScenario = computed(() => props.demonstration || mockMode || syntheticScenario.value)
// Labels follow the loaded scenario type, so a historical replay on /demo is not called training.
const trainingLabel = computed(() => scenario.value ? syntheticScenario.value : trainingScenario.value)
const provenanceSources = computed(() => forecast.value?.manifest.sources ?? scenario.value?.data_sources ?? [])
const routeFound = computed(() => {
  if (state.value !== 'route_available' && state.value !== 'evacuating') return undefined
  return route.value?.status === 'route_found' ? route.value : undefined
})
// Dashed straight line from the chosen point to the attached road node. It is not part of the evaluated route.
const routeAccess = computed<LineString | undefined>(() => {
  const start = routeFound.value?.geometry.coordinates[0]
  const chosen = routeOrigin.value?.coordinates
  return routeFound.value?.origin_attachment_m !== undefined && start && chosen
    ? { type: 'LineString', coordinates: [chosen, start] } : undefined
})
// Off-graph starts can be chosen on the map for live incidents and historical replays.
const mapStartAvailable = computed(() => currentScenario.value || (!trainingScenario.value && !syntheticScenario.value))
const visibleForecast = computed(() => action.value.forecastReady && action.value.connected && !action.value.stale ? forecast.value : undefined)
const showMap = computed(() => Boolean(incident.value && (props.demonstration ? visibleForecast.value : scenario.value || visibleForecast.value)
  && state.value !== 'assistance_required' && state.value !== 'alert_received'))
const demoRoutingUnavailable = computed(() => discoveredDemo.value?.routeDataAvailable === false
  && discoveredDemo.value.forecastId === forecast.value?.manifest.forecast_id)
const needsRouteInputs = computed(() =>
  action.value.forecastReady && Boolean(forecast.value) && !demoRoutingUnavailable.value
  && ['location_required', 'route_invalidated', 'no_route', 'insufficient_data'].includes(state.value),
)
const canRequestRoute = computed(() => currentScenario.value ? canLocate || Boolean(manualPosition.value) : Boolean(point.value && departure.value))
const startPromptText = computed(() => mapStartAvailable.value
  ? 'Choose a starting point first: pick it on the map or in Route options.'
  : 'Choose a starting point first in Route options.')
const routeStartLabel = computed(() => manualPosition.value && (currentScenario.value || start.value === 'manual') ? 'Selected map point'
  : currentScenario.value ? 'Confirmed GPS position' : origins.value.find(({ id }) => id === start.value)?.name ?? 'Starting position')
const routeGuidance = computed(() => showingSteps.value && routeFound.value ? [
  tr('Start at {position}.', { position: tr(routeStartLabel.value) }),
  tr('Follow the highlighted driving route on the map.'),
  tr('Confirm arrival at {destination}.', { destination: tr(routeFound.value.destination.name) }),
] : undefined)
const arrived = computed(() => state.value === 'arrived')
const copy = computed(() => {
  if (state.value === 'assistance_required') return guidance.assistance_required
  if (linkError.value) return { title: props.demonstration ? demoCopy.unavailable : 'Open an incident link', description: '' }
  if (resolvingDemo.value) return { title: 'Checking demonstration availability', description: '' }
  if (action.value.officialInstruction) return { title: 'Follow the official instruction', description: action.value.officialInstruction }
  if (routeFound.value) {
    return { ...guidance.route_available, title: tr('Route to {destination}', { destination: tr(routeFound.value.destination.name) }) }
  }
  if (state.value === 'forecast_unavailable') {
    if (loading.value) return { title: 'Checking incident details', description: '' }
    if (loadError.value) return { title: props.demonstration ? demoCopy.unavailable : 'Could not load incident details', description: '' }
    if (props.demonstration && incident.value?.forecast_id === null) return { title: demoCopy.unavailable, description: demoCopy.noForecast }
    if (incident.value?.forecast_id) return { title: 'Forecast data is unavailable', description: 'Refresh to check the published data.' }
  }
  if (state.value === 'location_required' && currentScenario.value) {
    return { title: 'Confirm your starting point', description: 'Use a fresh GPS position or pick a starting point on the map.' }
  }
  if (demoRoutingUnavailable.value && visibleForecast.value) return { title: 'Training forecast', description: '' }
  return guidance[state.value]
})

const numberedMessages = [
  /^The configured (\d+(?:\.\d+)?) s temporal margin is a demonstration assumption without empirical validation\.$/,
  /^Start attached to the nearest road node (\d+) m away; the access leg to it is not evaluated against the hazard\.$/,
  /^The origin is outside the road network: no drivable road node lies within (\d+(?:\.\d+)?) m \(origin_outside_road_network\)\.$/,
]
const numberedTemplates = [
  'The configured {seconds} s temporal margin is a demonstration assumption without empirical validation.',
  'Start attached to the nearest road node {seconds} m away; the access leg to it is not evaluated against the hazard.',
  'The origin is outside the road network: no drivable road node lies within {seconds} m (origin_outside_road_network).',
]

function routeWarning(warning: string) {
  for (const [index, pattern] of numberedMessages.entries()) {
    const value = pattern.exec(warning)?.[1]
    if (value) return tr(numberedTemplates[index]!, { seconds: value })
  }
  return tr(warning)
}

function openHelp() {
  dispatch({ type: 'assistance_changed', needed: true })
}

async function setSteps(visible: boolean) {
  showingSteps.value = visible
  await nextTick()
  routeCard.value?.focusHeading()
}

function confirmRouteStart() {
  showingSteps.value = false
  dispatch({ type: 'evacuation_started' })
}

function confirmArrival() {
  if (state.value !== 'evacuating' || !routeFound.value) return
  arrivedDestination.value = routeFound.value.destination
  dispatch({ type: 'arrival_confirmed' })
}

async function toggleStartOptions() {
  if (!currentScenario.value) {
    startDialog.value?.open()
    return
  }
  editingStart.value = !editingStart.value
  selectingStart.value = false
  if (!editingStart.value) return
  await nextTick()
  chooseStart.value?.focus()
}

function useMapStart(position: Position) {
  confirmManual(...position)
  selectingStart.value = false
}

// Shown when "Find driving route" is pressed before a usable start exists, so the button is never a silent no-op.
const startPrompt = ref(false)
watch([() => point.value, () => manualPosition.value], () => { startPrompt.value = false })

async function promptForStart() {
  startPrompt.value = true
  if (!currentScenario.value) {
    startDialog.value?.open()
    return
  }
  editingStart.value = true
  await nextTick()
  chooseStart.value?.focus()
}

function requestRoute(useGeolocation = false) {
  if (!useGeolocation && !canRequestRoute.value) {
    void promptForStart()
    return
  }
  startPrompt.value = false
  startDialog.value?.close()
  if (useGeolocation) manualPosition.value = undefined
  selectingStart.value = false
  editingStart.value = false
  void calculate()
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
watch(state, () => {
  if (title.value) title.value.focus({ preventScroll: true })
  else routeCard.value?.focusHeading()
}, { flush: 'post' })
watch(routeFound, (route) => { if (!route) showingSteps.value = false })
watch(incidentId, () => { editingStart.value = false; selectingStart.value = false; arrivedDestination.value = undefined })
watch(showMap, (visible) => { if (!visible) { mapReady.value = false; selectingStart.value = false } })
</script>

<template>
  <div class="citizen-calm citizen-calm--app" :class="{ 'citizen-calm--demo': mockMode }">
    <header class="calm-header">
      <div class="calm-brand">
        <strong><span aria-hidden="true">❯❯</span> WHICH WAY</strong>
        <small v-if="trainingLabel">{{ tr('Training scenario') }}</small>
        <small v-else-if="scenario?.scenario_type === 'historical'">{{ tr('Historical replay') }}</small>
      </div>
      <div class="calm-header-actions">
        <LanguageSwitch />
        <button type="button" class="calm-help" @click="openHelp"><span aria-hidden="true">?</span> {{ tr('Help') }}</button>
      </div>
    </header>
    <main class="calm-main" :class="{ 'calm-main--navigation': showMap, 'calm-main--route': routeFound && !editingStart,
      'calm-main--guidance': routeGuidance, 'calm-main--arrived': arrived }">
      <section class="calm-card calm-action-card" :data-action-state="state" aria-labelledby="citizen-title">
        <CitizenRouteCard v-if="routeFound && !editingStart" ref="route-card"
          :title="tr(copy.title)"
          :duration="tr('{minutes} min {seconds} s', { minutes: Math.floor(routeFound.duration_s / 60), seconds: routeFound.duration_s % 60 })"
          :arrival="arrivalTime(routeFound.estimated_arrival_time)" :confirming="state === 'evacuating'"
          :warnings="!trainingLabel && Boolean(routeFound.warnings.length)" :guidance="routeGuidance" :attachment="routeFound.origin_attachment_m"
          @steps="setSteps(true)" @close-steps="setSteps(false)" @begin="confirmRouteStart" @arrival="confirmArrival"
          @start="toggleStartOptions" @details="routeDetails?.open()" />
        <div v-if="arrived" class="calm-action-content calm-arrival">
          <h1 id="citizen-title" ref="title" tabindex="-1">{{ tr(copy.title) }}</h1>
          <strong v-if="arrivedDestination">{{ tr(arrivedDestination.name) }}</strong>
          <p>{{ tr(copy.description) }}</p>
          <RouterLink class="calm-primary" to="/">{{ tr(demoCopy.home) }}</RouterLink>
        </div>
        <div v-else class="calm-action-content">
          <h1 v-if="!routeFound || editingStart" id="citizen-title" ref="title" tabindex="-1">{{ tr(editingStart ? 'Change starting point' : copy.title) }}</h1>
          <p v-if="demonstration && !routeFound && trainingLabel" class="calm-training">{{ tr('Training data, forecast and routes') }}</p>
          <p v-else-if="!routeFound && scenario?.scenario_type === 'historical'" class="calm-training">{{ tr('Recorded data from a past wildfire · model forecast and routes') }}</p>
          <p v-if="copy.description && !routeFound">{{ tr(copy.description) }}</p>
          <details v-if="scenario && !routeFound && state !== 'assistance_required'" class="calm-provenance">
            <summary>{{ tr('Where this data comes from') }}</summary>
            <ScenarioProvenance :scenario-type="scenario.scenario_type" :sources="provenanceSources"
              :limitations="forecast?.manifest.limitations" :model="forecast ? forecast.manifest.model : undefined" />
          </details>

          <template v-if="state === 'assistance_required'">
            <p v-if="!incidentId || scenario"><a class="calm-help-call" href="tel:112">{{ tr('Call 112 in Ukraine') }}</a></p>
            <p v-else>{{ tr('Emergency number in Ukraine · 112. The scenario is awaiting confirmation.') }}</p>
            <p v-if="trainingLabel"><small>{{ tr('This is a training scenario. Call 112 only in a real emergency.') }}</small></p>
            <p v-if="mockMode" class="calm-help-links">
              <RouterLink v-if="incidentId" :to="{ name: 'demo-alert', query: { incident_id: incidentId } }">{{ tr('Simulated alert') }}</RouterLink>
              <a href="/operator">{{ tr('Operator Dashboard') }}</a>
            </p>
            <button type="button" @click="dispatch({ type: 'assistance_changed', needed: false })">{{ tr('Return to incident') }}</button>
          </template>

          <template v-else-if="state === 'alert_received' && !linkError">
            <strong v-if="action.demoAlert && !action.officialInstruction" class="demo-label">{{ tr('Simulated emergency alert') }}</strong>
            <button v-if="action.demoAlert && !action.officialInstruction" class="calm-primary" type="button"
              @click="dispatch({ type: 'demo_alert_acknowledged' })">{{ tr('View incident instructions') }}</button>
          </template>

          <template v-else>
            <StatusMessage :loading="resolvingDemo || (loading && !forecast)" :error="linkError || loadError" />
            <button v-if="demonstration && linkError && navigation.query.incident_id === undefined" type="button"
              class="calm-primary" @click="demoRetry++">{{ tr('Retry demonstration') }}</button>
            <RouterLink v-if="demonstration && !routeFound" to="/">{{ tr(demoCopy.home) }}</RouterLink>
            <p v-if="demoRoutingUnavailable" role="status">{{ tr(demoCopy.noRoutes) }}</p>

            <template v-if="routeFound">
              <MapDialog ref="route-details" :title="tr('Route and forecast details')">
                <p v-if="scenario">{{ tr('Scenario') }} · {{ scenario.name }}</p>
                <p v-if="copy.description">{{ tr(copy.description) }}</p>
                <ul v-if="routeFound.warnings.length" class="compact-list calm-warnings">
                  <li v-for="warning in routeFound.warnings" :key="warning">{{ routeWarning(warning) }}</li>
                </ul>
                <p>{{ tr('Destination') }} · {{ tr(routeFound.destination.name) }} · {{ tr(routeFound.destination.verification_status.replaceAll('_', ' ')) }}</p>
                <p>{{ tr('Departure used for this calculation') }} · {{ formatUtc(routeDeparture) }}</p>
                <p>{{ tr('Estimated arrival') }} · {{ formatUtc(routeFound.estimated_arrival_time) }}</p>
                <p>{{ tr('Map orientation uses the initial route segment. The marker shows the route’s starting point.') }}</p>
                <p v-if="forecast">{{ tr('Forecast version') }} <code>{{ forecast.manifest.forecast_id }}</code> · {{ forecast.manifest.scenario_type }}
                  · {{ tr('created') }} {{ formatUtc(forecast.manifest.created_at) }} · {{ tr('confirmed') }} {{ formatUtc(verifiedAt) }}</p>
                <ScenarioProvenance v-if="forecast" compact :scenario-type="forecast.manifest.scenario_type" :sources="forecast.manifest.sources"
                  :limitations="forecast.manifest.limitations" :model="forecast.manifest.model" />
                <p v-if="verifiedAt" class="calm-freshness">{{ tr('Experimental model · checked {time}', { time: localTime(verifiedAt) }) }}</p>
              </MapDialog>
            </template>

            <template v-if="needsRouteInputs">
              <p v-if="route && route.status !== 'route_found'">{{ routeWarning(route.reason) }}</p>
              <ul v-if="route && route.status !== 'route_found' && route.warnings.length" class="compact-list">
                <li v-for="warning in route.warnings" :key="warning">{{ routeWarning(warning) }}</li>
              </ul>
            </template>
            <!-- Also rendered next to a found route, so "Change starting point" on the route card can open this dialog. -->
            <template v-if="!currentScenario && !demoRoutingUnavailable && (trainingScenario ? Boolean(forecast) : needsRouteInputs || Boolean(routeFound))">
              <button v-if="!routeFound" class="calm-text-button" type="button" @click="toggleStartOptions">
                {{ tr('Route options') }}
              </button>
              <MapDialog ref="start-dialog" :title="tr('Route options')">
                <div class="calm-fields">
                <label class="field">{{ tr('Starting position') }}
                  <select v-model="start" required>
                    <option value="" disabled>{{ tr('Select a starting position') }}</option>
                    <option v-for="origin in origins" :key="origin.id" :value="origin.id">{{ tr(origin.name) }} · {{ tr('demonstration start point') }}</option>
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
                      {{ tr(item.name) }} · {{ tr(item.verification_status.replaceAll('_', ' ')) }}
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
                <p v-if="startPrompt" role="status">{{ tr(startPromptText) }}</p>
                <button class="calm-primary" type="button" :disabled="routing || loading"
                  @click="requestRoute()">{{ tr('Find driving route') }}</button>
              </MapDialog>
            </template>
            <template v-if="needsRouteInputs || (editingStart && routeFound && currentScenario)">
              <p v-if="selectingStart" role="status">{{ tr('Select the starting point on the map.') }}</p>
              <p v-else-if="startPrompt" role="status" class="calm-start-prompt">{{ tr(startPromptText) }}</p>
              <p v-else-if="manualPosition && (currentScenario || start === 'manual')">{{ tr('Map starting point selected') }}</p>
              <button v-if="currentScenario && canLocate" class="calm-primary" type="button" :disabled="routing || loading"
                @click="requestRoute(true)">{{ tr(locating ? 'Confirming location…' : 'Use my location and check route') }}</button>
              <button v-if="!currentScenario || manualPosition" class="calm-primary" type="button"
                :disabled="routing || loading || selectingStart" @click="requestRoute()">
                {{ tr('Find driving route') }}
              </button>
              <button v-if="mapStartAvailable && mapReady" ref="choose-start" type="button" :aria-pressed="selectingStart"
                @click="selectingStart = !selectingStart">
                {{ tr(selectingStart ? 'Cancel' : 'Choose start on map') }}
              </button>
              <p><small>{{ tr('Driving only. Follow official instructions from emergency services.') }}</small></p>
            </template>
            <StatusMessage :loading="routing" :error="routeError" />

            <button v-if="incidentId && !routeFound && !needsRouteInputs && !demoRoutingUnavailable && state !== 'arrived'" class="calm-primary"
              type="button" :disabled="loading" @click="refresh">{{ tr(loadError ? 'Retry incident' : 'Refresh incident') }}</button>
          </template>
          <button v-if="incident && !routeFound" class="calm-text-button" type="button" @click="incidentDetails?.open()">
            {{ tr('Incident details') }}
          </button>
          <MapDialog v-if="incident && !routeFound" ref="incident-details" :title="tr('Incident details')">
            <p>{{ tr('Incident') }} <code>{{ incident.incident_id }}</code> · {{ incident.status }}</p>
            <p v-if="scenario">{{ scenario.name }}</p>
            <ScenarioProvenance v-if="scenario" :scenario-type="scenario.scenario_type" :sources="provenanceSources"
              :limitations="forecast?.manifest.limitations" :model="forecast ? forecast.manifest.model : undefined" />
            <ForecastDetails v-if="visibleForecast" v-model="offset" :data="visibleForecast" />
            <template v-if="scenario && !forecast">
              <h2>{{ tr('Demonstration starting positions') }}</h2>
              <ul v-if="origins.length" class="compact-list">
                <li v-for="origin in origins" :key="origin.id">
                  {{ tr(origin.name) }} · {{ tr('demonstration start point') }}<br />
                  <small>{{ tr('Longitude') }} {{ origin.position.coordinates[0] }}°, {{ tr('Latitude') }} {{ origin.position.coordinates[1] }}°</small>
                </li>
              </ul>
              <p v-else>{{ tr('No demonstration starting positions available.') }}</p>
            </template>
          </MapDialog>
          <div v-if="!mockMode && !routeFound" class="calm-meta"><ModeStatus @retry="refresh" /></div>
        </div>
        <button v-if="editingStart && routeFound" class="calm-text-button" type="button" @click="toggleStartOptions">{{ tr('Cancel') }}</button>
      </section>

      <section v-if="showMap" id="citizen-map" class="calm-map-panel" :aria-label="tr('Evacuation map and forecast')">
        <ForecastMap class="calm-map" :label="tr('Evacuation map')" :data="arrived ? undefined : visibleForecast" :bounds="arrived ? undefined : scenario?.bounds"
          :offset="offset" :road-offset="routeRoadOffset" :route="routeFound?.geometry" :destination="arrived ? arrivedDestination : routeFound?.destination"
          :access="routeAccess" :selecting="selectingStart" @ready="mapReady = true" @select-position="useMapStart" navigation />
        <p v-if="scenario && !routeFound && !arrived" class="calm-map-name">{{ scenario.name }}</p>
      </section>
      <ScenarioNotice class="calm-notice" :notice-key="showMap && visibleForecast && !arrived ? incidentId : undefined"
        :message="tr(trainingLabel ? 'Wildfire training scenario' : scenario?.scenario_type === 'historical' ? 'Historical wildfire replay' : 'Wildfire forecast')" />
    </main>
    <footer v-if="!showMap">{{ tr('Experimental decision-support prototype. Follow official instructions from emergency services.') }}</footer>
  </div>
</template>

<style scoped src="./calm.css"></style>
