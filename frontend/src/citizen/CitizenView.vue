<script setup lang="ts">
import { tr } from '../shared/locale'
import { computed, defineAsyncComponent, defineComponent, h, nextTick, ref, useTemplateRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useQueryStart } from './queryStart'
import type { Destination, LineString, Position } from '../api/types'
import ModeStatus from '../shared/ModeStatus.vue'
import MapDialog from '../shared/MapDialog.vue'
import ProjectMenu from '../shared/ProjectMenu.vue'
import { attachmentText, closestFireText, destinationFireText, destinationLabel, formatAverageSpeed, formatDistance, roadTypesText,
  speedAssumptions, verificationText } from '../shared/routeMetrics'
import ScenarioNotice from '../shared/ScenarioNotice.vue'
import ScenarioProvenance from '../shared/ScenarioProvenance.vue'
import CitizenRouteCard from './CitizenRouteCard.vue'
import StatusMessage from '../shared/StatusMessage.vue'
import { mockMode } from '../shared/mode'
import { formatUtc } from '../shared/time'
import { destinationAtRisk, riskLabels, riskSummary, routeRisk } from '../api/routeRisk'
import { guidance } from './action/presentation'
import { routeUnsafe } from './action/engine'
import { id } from '../api/validation'
import { useCitizen } from './useCitizen'
import { arrivalText, formatDuration, travelModes, travelOption } from './travelOptions'

const ForecastMap = defineAsyncComponent({
  loader: () => import('../map/ForecastMap.vue'),
  errorComponent: defineComponent({
    render: () => h('p', { role: 'status' }, tr('The map could not be loaded. Text instructions remain available.')),
  }),
})
const ForecastDetails = defineAsyncComponent(() => import('../map/ForecastDetails.vue'))
const navigation = useRoute()
const incidentId = computed(() => {
  const requested = navigation.query.incident_id
  return id(requested) ? requested : ''
})
const linkError = computed(() => {
  if (incidentId.value) return ''
  return navigation.query.incident_id === undefined
    ? 'This link is missing an incident ID. Open the Citizen Interface from the Operator Dashboard.'
    : 'This link has an invalid incident ID. Open a current link from the Operator Dashboard.'
})
const {
  incident, scenario, forecast, offset, routeDeparture, routeOrigin, verifiedAt, origins, start, departure, destination, destinations,
  currentScenario, syntheticScenario, manualPosition, locating, locationError, canLocate, point, route, loading, routing,
  loadError, routeError, state, action, dispatch, refresh, calculate, confirmManual, routeOptions, travelMode, selectTravelMode,
} = useCitizen(incidentId)
useQueryStart({ query: () => navigation.query, incidentId, currentScenario, forecastReady: () => Boolean(forecast.value && verifiedAt.value), confirmManual, calculate })
const localTime = (value: string) => new Date(value).toLocaleTimeString('en-GB', { hour: 'numeric', minute: '2-digit' })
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
const trainingScenario = syntheticScenario
const trainingLabel = syntheticScenario
const provenanceSources = computed(() => forecast.value?.manifest.sources ?? scenario.value?.data_sources ?? [])
const routeFound = computed(() => {
  if (state.value !== 'route_available' && state.value !== 'evacuating') return undefined
  return route.value?.status === 'route_found' ? route.value : undefined
})
// Safe points are labelled by their distance from the fire; the map tag and arrival screen use the same label.
const routeDestination = computed<Destination | undefined>(() => routeFound.value
  && { ...routeFound.value.destination, name: destinationLabel(routeFound.value) })
const safePoint = computed(() => routeFound.value?.destination.kind === 'safe_point')
const routeRoads = computed(() => roadTypesText(routeFound.value?.route_summary))
const assessedRoute = computed(() => ['route_available', 'evacuating', 'no_route', 'insufficient_data', 'already_safe'].includes(state.value)
  ? route.value : undefined)
const unavailableRoute = computed(() => assessedRoute.value && assessedRoute.value.status !== 'route_found'
  ? assessedRoute.value : undefined)
const risk = computed(() => assessedRoute.value && routeRisk(assessedRoute.value))
const travelChoices = computed(() => assessedRoute.value && routeOptions.value
  ? travelModes.map((mode) => travelOption(mode, routeOptions.value![mode])) : undefined)
const walking = computed(() => travelMode.value === 'walking')
// The non-selected found alternative, drawn as a thin grey line for comparison.
const alternativeRoute = computed(() => {
  const other = routeFound.value && routeOptions.value?.[walking.value ? 'driving' : 'walking']
  return other?.status === 'route_found' ? other.geometry : undefined
})
const primaryReason = computed(() => risk.value && assessedRoute.value ? riskSummary(risk.value, assessedRoute.value) : '')
// The refusal names its reason once; a mode line repeats a reason only where it differs.
const refusalReason = computed(() => unavailableRoute.value?.status === 'already_safe' ? unavailableRoute.value.reason : primaryReason.value)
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
const showMap = computed(() => Boolean(incident.value && (scenario.value || visibleForecast.value)
  && state.value !== 'assistance_required' && state.value !== 'alert_received'))
const needsRouteInputs = computed(() =>
  action.value.forecastReady && Boolean(forecast.value)
  && ['location_required', 'route_invalidated', 'no_route', 'insufficient_data', 'already_safe'].includes(state.value),
)
const canRequestRoute = computed(() => currentScenario.value ? canLocate || Boolean(manualPosition.value) : Boolean(point.value && departure.value))
const startPromptText = computed(() => mapStartAvailable.value
  ? 'Choose a starting point first: pick it on the map or in Route options.'
  : 'Choose a starting point first in Route options.')
const routeStartLabel = computed(() => manualPosition.value && (currentScenario.value || start.value === 'manual') ? 'Selected map point'
  : currentScenario.value ? 'Confirmed GPS position' : origins.value.find(({ id }) => id === start.value)?.name ?? 'Starting position')
const routeGuidance = computed(() => showingSteps.value && routeFound.value ? [
  tr('Start at {position}.', { position: tr(routeStartLabel.value) }),
  ...(walking.value ? [
    tr('Walk to {destination} along the dotted route on the map.', { destination: tr(safePoint.value ? 'the safe point' : routeDestination.value!.name) }),
    tr('Keep to paths and roads away from smoke; walking times are estimates.'),
  ] : [tr('Follow the highlighted driving route on the map.')]),
  // An unsafe route is shown for review only and cannot be started, so it has no arrival step.
  ...(risk.value?.level === 'unsafe' ? [] : [
    tr('Confirm arrival at {destination}.', { destination: tr(safePoint.value ? 'the safe point' : routeDestination.value!.name) }),
  ]),
] : undefined)
const arrived = computed(() => state.value === 'arrived')
const copy = computed(() => {
  if (state.value === 'assistance_required') return guidance.assistance_required
  if (linkError.value) return { title: 'Open an incident link', description: '' }
  if (action.value.officialInstruction) return { title: 'Follow the official instruction', description: action.value.officialInstruction }
  if (routeFound.value) {
    const label = tr(routeDestination.value!.name)
    return { ...guidance.route_available, title: safePoint.value ? label : tr('Route to {destination}', { destination: label }) }
  }
  if (state.value === 'forecast_unavailable') {
    if (loading.value) return { title: 'Checking incident details', description: '' }
    if (loadError.value) return { title: 'Could not load incident details', description: '' }
    if (incident.value?.forecast_id) return { title: 'Forecast data is unavailable', description: 'Refresh to check the published data.' }
  }
  if (state.value === 'location_required' && currentScenario.value) {
    return { title: 'Confirm your starting point', description: 'Use a fresh GPS position or pick a starting point on the map.' }
  }
  return guidance[state.value]
})

async function setSteps(visible: boolean) {
  showingSteps.value = visible
  await nextTick()
  routeCard.value?.focusHeading()
}

function confirmRouteStart() {
  // The card disables "Start route" for an unsafe route; the engine refuses it as well.
  if (routeUnsafe(routeFound.value ?? null)) return
  showingSteps.value = false
  dispatch({ type: 'evacuation_started' })
}

function confirmArrival() {
  if (state.value !== 'evacuating' || !routeFound.value) return
  arrivedDestination.value = routeDestination.value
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

// Shown when "Find route" is pressed before a usable start exists, so the button is never a silent no-op.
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

const autoTrainingReady = computed(() => trainingScenario.value && !currentScenario.value && state.value === 'location_required'
  && needsRouteInputs.value && canRequestRoute.value && !loading.value)
let autoTrainingStarted = false
watch([incidentId, autoTrainingReady], ([id, ready], [previousId]) => {
  if (id !== previousId) autoTrainingStarted = false
  if (id && ready && !autoTrainingStarted) {
    autoTrainingStarted = true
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
  <div class="citizen-calm citizen-calm--app">
    <header class="calm-header">
      <div class="calm-brand">
        <strong><span aria-hidden="true">❯❯</span> WHICH WAY</strong>
        <small v-if="trainingLabel">Training scenario · synthetic data</small>
        <small v-else-if="scenario?.scenario_type === 'historical'">{{ tr('Historical replay') }}</small>
      </div>
      <div class="calm-header-actions">
        <ProjectMenu :training="trainingLabel" />
      </div>
    </header>
    <main class="calm-main" :class="{ 'calm-main--navigation': showMap, 'calm-main--route': routeFound && !editingStart,
      'calm-main--guidance': routeGuidance, 'calm-main--arrived': arrived }">
      <section class="calm-card calm-action-card" :data-action-state="state" :data-risk="risk?.level" aria-labelledby="citizen-title">
        <CitizenRouteCard v-if="routeFound && risk && !editingStart" ref="route-card"
          :title="tr(copy.title)"
          :distance="formatDistance(routeFound.distance_m)" :duration="tr(formatDuration(routeFound.duration_s))"
          :mode="travelMode" :options="travelChoices"
          :arrival="tr(arrivalText(routeFound.estimated_arrival_time, currentScenario, routeDeparture))"
          :attachment="tr(attachmentText(routeFound.origin_attachment_m))" :roads="tr(routeRoads)" :verification="tr(verificationText(routeFound))" @mode="selectTravelMode"
          :confirming="state === 'evacuating'" :risk-level="risk.level" :risk-reason="primaryReason" :guidance="routeGuidance"
          @steps="setSteps(true)" @close-steps="setSteps(false)" @begin="confirmRouteStart" @arrival="confirmArrival"
          @start="toggleStartOptions" @details="routeDetails?.open()" />
        <div v-if="arrived" class="calm-action-content calm-arrival">
          <h1 id="citizen-title" ref="title" tabindex="-1">{{ tr(copy.title) }}</h1>
          <strong v-if="arrivedDestination">{{ tr(arrivedDestination.name) }}</strong>
          <p>{{ tr(copy.description) }}</p>
          <RouterLink class="calm-primary" to="/">{{ tr('Back to your location') }}</RouterLink>
        </div>
        <div v-else class="calm-action-content" :class="{ 'calm-action-content--refusal': unavailableRoute }">
          <h1 v-if="!routeFound || editingStart" id="citizen-title" ref="title" tabindex="-1">{{ tr(editingStart ? 'Change starting point' : copy.title) }}</h1>
          <p v-if="!routeFound && !unavailableRoute && scenario?.scenario_type === 'historical'" class="calm-training">{{ tr('Recorded data from a past wildfire · model forecast and routes') }}</p>
          <p v-if="copy.description && !routeFound && !risk">{{ tr(copy.description) }}</p>
          <details v-if="scenario && !routeFound && !unavailableRoute && state !== 'assistance_required'" class="calm-provenance">
            <summary>{{ tr('Where this data comes from') }}</summary>
            <ScenarioProvenance :scenario-type="scenario.scenario_type" :sources="provenanceSources"
              :limitations="forecast?.manifest.limitations" :model="forecast ? forecast.manifest.model : undefined" />
          </details>

          <template v-if="state === 'assistance_required'">
            <p v-if="!incidentId || scenario"><a class="calm-help-call" href="tel:112">{{ tr('Call 112 in Ukraine') }}</a></p>
            <p v-else>{{ tr('Emergency number in Ukraine · 112. The scenario is awaiting confirmation.') }}</p>
            <p v-if="trainingLabel"><small>{{ tr('This is a training scenario. Call 112 only in a real emergency.') }}</small></p>
            <button type="button" @click="dispatch({ type: 'assistance_changed', needed: false })">{{ tr('Return to incident') }}</button>
          </template>


          <template v-else>
            <StatusMessage :loading="loading && !forecast" :error="linkError || loadError" />

            <template v-if="routeFound">
              <MapDialog ref="route-details" :title="tr('Route and forecast details')">
                <p v-if="scenario">{{ tr('Scenario') }} · {{ scenario.name }}</p>
                <p v-if="copy.description">{{ tr(copy.description) }}</p>
                <ul v-if="risk?.reasons.length" class="compact-list calm-warnings">
                  <li v-for="(reason, index) in risk.reasons" :key="index">{{ reason.message }}
                    <small v-if="reason.at"> · {{ formatUtc(reason.at) }}</small>
                  </li>
                </ul>
                <p>{{ tr('Destination') }} · {{ tr(routeDestination!.name) }} · {{ tr(routeFound.destination.verification_status.replaceAll('_', ' ')) }}</p>
                <p v-if="safePoint">{{ tr('A safe point is a place on the road network outside the modeled fire, not a named place.') }}</p>
                <p v-if="routeRoads">{{ tr('Roads on the route') }} · {{ tr(routeRoads) }}</p>
                <p v-if="closestFireText(routeFound.route_summary)" class="route-fire-distance">{{ tr(closestFireText(routeFound.route_summary)) }}</p>
                <p v-if="destinationFireText(routeFound.route_summary)" class="route-fire-distance">{{ tr(destinationFireText(routeFound.route_summary)) }}</p>
                <p>{{ tr('Departure used for this calculation') }} · {{ formatUtc(routeDeparture) }}</p>
                <p>{{ tr('Estimated arrival') }} · {{ formatUtc(routeFound.estimated_arrival_time) }}</p>
                <p v-if="routeFound.duration_s > 0">Average route speed · {{ formatAverageSpeed(routeFound.distance_m, routeFound.duration_s) }}</p>
                <p>{{ speedAssumptions }}</p>
                <p>{{ tr('Map orientation uses the initial route segment. The marker shows the route’s starting point.') }}</p>
                <p v-if="forecast">{{ tr('Forecast version') }} <code>{{ forecast.manifest.forecast_id }}</code> · {{ forecast.manifest.scenario_type }}
                  · {{ tr('created') }} {{ formatUtc(forecast.manifest.created_at) }} · {{ tr('confirmed') }} {{ formatUtc(verifiedAt) }}</p>
                <ScenarioProvenance v-if="forecast" compact :scenario-type="forecast.manifest.scenario_type" :sources="forecast.manifest.sources"
                  :limitations="forecast.manifest.limitations" :model="forecast.manifest.model" />
                <p v-if="verifiedAt" class="calm-freshness">{{ tr('Experimental model · checked {time}', { time: localTime(verifiedAt) }) }}</p>
              </MapDialog>
            </template>

            <div v-if="unavailableRoute && risk" class="calm-refusal">
              <p><strong>{{ unavailableRoute.status === 'already_safe' ? 'Already outside the fire area' : riskLabels[risk.level] }}</strong><template
                v-if="refusalReason"> · {{ refusalReason }}</template></p>
              <ul v-if="travelChoices" class="calm-modes" :aria-label="tr('Travel modes')">
                <li v-for="option in travelChoices" :key="option.mode">
                  <button type="button" :aria-pressed="option.mode === travelMode" :disabled="!option.available"
                    @click="selectTravelMode(option.mode)">{{ tr(option.name) }} · {{ tr(option.note ?? option.label) }}</button>
                  <small v-if="option.reason && option.reason !== refusalReason">{{ option.reason }}</small>
                </li>
              </ul>
              <p>Follow official instructions from emergency services.</p>
            </div>
            <!-- Also rendered next to a found route, so "Change starting point" on the route card can open this dialog. -->
            <template v-if="!currentScenario && (trainingScenario ? Boolean(forecast) : needsRouteInputs || Boolean(routeFound))">
              <button v-if="!routeFound" :class="unavailableRoute ? 'calm-primary' : 'calm-text-button'" type="button" @click="toggleStartOptions">
                {{ unavailableRoute ? 'Change route options' : 'Route options' }}
              </button>
              <MapDialog ref="start-dialog" :title="tr('Route options')">
                <div class="calm-fields">
                <label class="field">{{ tr('Starting position') }}
                  <select v-model="start" required>
                    <option value="" disabled>{{ tr('Select a starting position') }}</option>
                    <option v-for="origin in origins" :key="origin.id" :value="origin.id">{{ tr(origin.name) }} · {{ tr('example start point') }}</option>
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
                  @click="requestRoute()">{{ tr('Find route') }}</button>
              </MapDialog>
            </template>
            <template v-if="needsRouteInputs || (editingStart && routeFound && currentScenario)">
              <p v-if="selectingStart" role="status">{{ tr('Select the starting point on the map.') }}</p>
              <p v-else-if="startPrompt" role="status" class="calm-start-prompt">{{ tr(startPromptText) }}</p>
              <p v-else-if="!unavailableRoute && manualPosition && (currentScenario || start === 'manual')">{{ tr('Map starting point selected') }}</p>
              <button v-if="!unavailableRoute && (!currentScenario || manualPosition)" class="calm-primary" type="button"
                :disabled="routing || loading || selectingStart" @click="requestRoute()">
                {{ tr('Find route') }}
              </button>
              <button v-if="mapStartAvailable && mapReady" ref="choose-start" type="button" :aria-pressed="selectingStart"
                :class="{ 'calm-primary': currentScenario && !selectingStart && (unavailableRoute || (!canLocate && !manualPosition)) }"
                @click="selectingStart = !selectingStart">
                {{ selectingStart ? 'Cancel' : unavailableRoute ? 'Choose another start on map' : 'Choose start on map' }}
              </button>
              <button v-if="currentScenario && canLocate && !selectingStart" type="button" :disabled="routing || loading"
                :class="{ 'calm-primary': unavailableRoute ? !mapReady : !manualPosition }"
                @click="requestRoute(true)">
                {{ locating ? 'Confirming location…' : 'Use my location' }}
              </button>
            </template>
            <StatusMessage :loading="routing" :error="routeError" />

            <button v-if="incidentId && !routeFound && !needsRouteInputs && state !== 'arrived'" class="calm-primary"
              type="button" :disabled="loading" @click="refresh">{{ tr(loadError ? 'Retry incident' : 'Refresh incident') }}</button>
          </template>
          <button v-if="incident && !routeFound" class="calm-text-button" type="button" @click="incidentDetails?.open()">
            {{ unavailableRoute ? 'Details' : 'Incident details' }}
          </button>
          <MapDialog v-if="incident && !routeFound" ref="incident-details"
            :title="unavailableRoute ? 'Route and incident details' : 'Incident details'">
            <details v-if="unavailableRoute && risk?.reasons.length">
              <summary>Route assessment</summary>
              <ul class="compact-list">
                <li v-for="(reason, index) in risk.reasons" :key="index">{{ reason.message }}
                  <small v-if="reason.at"> · {{ formatUtc(reason.at) }}</small>
                </li>
              </ul>
            </details>
            <p>{{ tr('Incident') }} <code>{{ incident.incident_id }}</code> · {{ incident.status }}</p>
            <p v-if="scenario">{{ scenario.name }}</p>
            <ScenarioProvenance v-if="scenario" :scenario-type="scenario.scenario_type" :sources="provenanceSources"
              :limitations="forecast?.manifest.limitations" :model="forecast ? forecast.manifest.model : undefined" />
            <ForecastDetails v-if="visibleForecast" v-model="offset" :data="visibleForecast" />
            <template v-if="scenario && !forecast">
              <h2>{{ tr('Example starting points') }}</h2>
              <ul v-if="origins.length" class="compact-list">
                <li v-for="origin in origins" :key="origin.id">
                  {{ tr(origin.name) }} · {{ tr('example start point') }}<br />
                  <small>{{ tr('Longitude') }} {{ origin.position.coordinates[0] }}°, {{ tr('Latitude') }} {{ origin.position.coordinates[1] }}°</small>
                </li>
              </ul>
              <p v-else>{{ tr('No example starting points available.') }}</p>
            </template>
          </MapDialog>
          <div v-if="!mockMode && !routeFound && !unavailableRoute" class="calm-meta"><ModeStatus @retry="refresh" /></div>
        </div>
        <button v-if="editingStart && routeFound" class="calm-text-button" type="button" @click="toggleStartOptions">{{ tr('Cancel') }}</button>
      </section>

      <section v-if="showMap" id="citizen-map" class="calm-map-panel" :aria-label="tr('Evacuation map and forecast')">
        <ForecastMap class="calm-map" :label="tr('Evacuation map')" :data="arrived ? undefined : visibleForecast" :bounds="arrived ? undefined : scenario?.bounds"
          :offset="offset" :road-offset="routeRoadOffset" :route="routeFound?.geometry" :destination="arrived ? arrivedDestination : routeDestination"
          :access="routeAccess" :route-risk="risk?.level" :destination-at-risk="destinationAtRisk(risk)"
          :travel-mode="travelMode" :alternative="alternativeRoute"
          :selecting="selectingStart" @ready="mapReady = true" @select-position="useMapStart" navigation />
        <p v-if="scenario && !routeFound && !arrived" class="calm-map-name">{{ scenario.name }}</p>
      </section>
      <ScenarioNotice class="calm-notice" :notice-key="showMap && visibleForecast && !arrived ? incidentId : undefined"
        :message="tr(trainingLabel ? 'Wildfire training scenario' : scenario?.scenario_type === 'historical' ? 'Historical wildfire replay' : 'Wildfire forecast')" />
    </main>
    <footer v-if="!showMap">{{ tr('Experimental decision-support prototype. Follow official instructions from emergency services.') }}</footer>
  </div>
</template>

<style scoped src="./calm.css"></style>
