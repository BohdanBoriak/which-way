<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import { validPosition } from '../api/routeResult'
import type { ComparedRoutes, RouteComparison, ScenarioDetail } from '../api/types'
import { comparisonProblem, riskLabels, riskSummary, routeRisk } from '../api/routeRisk'
import { forecastDestinations, type ForecastData } from '../map/artifacts'
import { frameForDeparture } from '../map/forecastFrame'
import StatusMessage from '../shared/StatusMessage.vue'
import { tr } from '../shared/locale'
import { attachmentText, closestFireText, destinationFireText, destinationLabel, formatAverageSpeed, formatDistance, roadTypesText,
  speedAssumptions } from '../shared/routeMetrics'
import { operatorDestinations, verifyOperatorDestination } from './routeDestination'
import { modeLabels, modeNotSupported, modeNotSupportedMessage, resultMode, routeRequest, travelModes, walkingDuration,
  walkingWarnings, type OperatorRouteRequest, type TravelMode } from './routeMode'
import { mockMode } from '../shared/mode'
import { atOffset, formatUtc, fromUtcInput, utcInput } from '../shared/time'

const props = defineProps<{ forecast: ForecastData; scenario: ScenarioDetail }>()
const emit = defineEmits<{ route: [result: ComparedRoutes | undefined, departure?: string, mode?: TravelMode]; showMap: [] }>()
const travelMode = defineModel<TravelMode>('travelMode', { default: 'driving' })
const manifest = props.forecast.manifest
const preview = manifest.schema_version === '1.1'
const publishedDestinations = forecastDestinations(props.forecast)
const synthetic = manifest.scenario_type === 'synthetic'
const destinations = operatorDestinations(manifest.scenario_type, props.scenario.evacuation_points, publishedDestinations)
const starts = props.scenario.demonstration_start_positions
const startId = ref(starts[0]?.id ?? 'custom')
const longitude = ref<number | string>(starts[0]?.position.coordinates[0] ?? '')
const latitude = ref<number | string>(starts[0]?.position.coordinates[1] ?? '')
watch(startId, (id) => {
  const chosen = starts.find((item) => item.id === id)
  if (chosen) [longitude.value, latitude.value] = chosen.position.coordinates
})
const destination = ref(synthetic ? destinations.find(({ destination_id }) => destination_id === 'destination_demo_01')?.destination_id
  ?? destinations[0]?.destination_id ?? '' : '')
const status = (value: string) => tr(value.replaceAll('_', ' '))
const departure = ref(utcInput(atOffset(manifest.forecast_reference_time, mockMode ? Math.min(300, manifest.forecast_horizon_s) : 0)))
const busy = ref(false)
const error = ref('')
const result = shallowRef<ComparedRoutes>()
const mode = ref<TravelMode>(travelMode.value)
const unsupported = computed(() => result.value && modeNotSupported(result.value.route))
const walkingNotes = computed(() => result.value && mode.value === 'walking' ? walkingWarnings(result.value.route) : [])
let pending: AbortController | undefined
const risk = computed(() => result.value && routeRisk(result.value.route))
const hasBlockers = computed(() => result.value?.explanation?.comparisons.some(({ first_blocking_constraint }) => first_blocking_constraint))
const strategyName = { fastest: 'Fastest', static: 'Static', adaptive: 'Adaptive' } as const
function comparisonDistance(entry: RouteComparison) {
  const route = result.value?.route
  const metres = entry.distance_m ?? (entry.strategy === 'adaptive' && entry.outcome === 'route_found' && route?.status === 'route_found'
    ? route.distance_m : undefined)
  return metres === undefined ? undefined : formatDistance(metres)
}

function clear() {
  pending?.abort()
  pending = undefined
  busy.value = false
  error.value = ''
  result.value = undefined
  emit('route', undefined)
}

async function submit() {
  if (busy.value || (synthetic && !destination.value)) return
  clear()
  const controller = pending = new AbortController()
  busy.value = true
  try {
    const coordinates = [longitude.value, latitude.value]
    if (!validPosition(coordinates)) throw new ApiError('Enter valid origin coordinates.')
    const requested = travelMode.value
    const body: OperatorRouteRequest = {
      incident_id: manifest.incident_id, forecast_id: manifest.forecast_id,
      origin: { type: 'Point', coordinates },
      departure_time: fromUtcInput(departure.value), travel_mode: requested,
    }
    if (destination.value) body.destination_id = destination.value
    const request = routeRequest(body)
    const answer = preview ? await api.compareRoutes(request, controller.signal)
      : { route: await api.route(request, controller.signal) }
    if (!controller.signal.aborted) {
      let echoed: TravelMode
      try { echoed = resultMode(answer.route, requested) } catch { throw new ApiError('The route response could not be verified.') }
      if (echoed !== requested) throw new ApiError('The route response is for a different travel mode.')
      verifyOperatorDestination(answer.route, destinations, manifest.scenario_type)
      if (answer.route.status === 'route_found' && (frameForDeparture(manifest, request.departure_time) === undefined
        || frameForDeparture(manifest, answer.route.estimated_arrival_time) === undefined)) {
        throw new ApiError('The route falls outside the published forecast window.')
      }
      mode.value = requested
      result.value = answer
      emit('route', answer, request.departure_time, requested)
    }
  } catch (cause) {
    if (!controller.signal.aborted) error.value = describeError(cause)
  } finally {
    if (pending === controller) {
      pending = undefined
      busy.value = false
    }
  }
}

watch([startId, longitude, latitude, destination, departure, travelMode], clear, { flush: 'sync' })
onBeforeUnmount(clear)
</script>

<template>
  <section class="panel">
    <h2>{{ tr('Route comparison') }}</h2>
    <p>{{ tr(travelMode === 'walking' ? 'Walking · forecast' : 'Driving · forecast') }} <code>{{ manifest.forecast_id }}</code> · {{ manifest.scenario_type }}</p>
    <p v-if="!preview">{{ tr('This forecast supports the standard Adaptive result. Comparisons require the Manifest 1.1 preview.') }}</p>
    <p v-if="synthetic && !destinations.length" role="status">{{ tr('This forecast has no eligible destination for comparison.') }}</p>
    <form v-else class="form-stack" @submit.prevent="submit">
      <label v-if="starts.length" class="field">{{ tr('Starting point (road graph node)') }}
        <select v-model="startId">
          <option v-for="item in starts" :key="item.id" :value="item.id">{{ item.name }} · {{ tr('example start point') }}</option>
          <option value="custom">{{ tr('Custom coordinates') }}</option>
        </select>
      </label>
      <small v-if="startId === 'custom'">{{ tr('Custom origins off the road graph are attached to the nearest usable road node within the configured distance (1.5 km by default).') }}</small>
      <div v-if="startId === 'custom'" class="field-pair">
        <label class="field">{{ tr('Origin longitude') }} <input v-model.number="longitude" type="number" min="-180" max="180" step="any" required /></label>
        <label class="field">{{ tr('Origin latitude') }} <input v-model.number="latitude" type="number" min="-90" max="90" step="any" required /></label>
      </div>
      <label class="field">{{ tr('Destination') }}
        <select v-model="destination" :required="synthetic">
          <option v-if="!synthetic" value="">{{ tr('Let the backend choose') }}</option>
          <option v-for="item in destinations" :key="item.destination_id" :value="item.destination_id">
            {{ item.name }} · {{ status(item.verification_status) }}
          </option>
        </select>
      </label>
      <fieldset class="mode-switch">
        <legend>{{ tr('Travel mode') }}</legend>
        <label v-for="item in travelModes" :key="item" :class="{ 'mode-switch--on': travelMode === item }">
          <input v-model="travelMode" type="radio" name="operator-travel-mode" :value="item" :disabled="busy" />{{ tr(modeLabels[item]) }}
        </label>
      </fieldset>
      <label class="field">{{ tr('Departure (model UTC)') }} <input v-model="departure" type="datetime-local" step="1" required /></label>
      <div><button type="submit" :disabled="busy">{{ tr(preview ? 'Compare routes' : 'Evaluate Adaptive route') }}</button></div>
    </form>
    <StatusMessage :loading="busy" :error="error" />
    <section v-if="result && risk" class="route-result" :data-risk="risk.level">
      <h3>{{ tr('Adaptive Routing result') }} · <span class="mode-tag" :data-mode="mode">{{ tr(modeLabels[mode]) }}</span> · {{ status(result.route.status) }}</h3>
      <p v-if="unsupported" class="mode-unsupported" role="alert">{{ tr(modeNotSupportedMessage) }}</p>
      <p v-else><strong>{{ riskLabels[risk.level] }}</strong><template v-if="riskSummary(risk, result.route)"> · {{ riskSummary(risk, result.route) }}</template></p>
      <template v-if="result.route.status === 'route_found'">
        <p>{{ destinationLabel(result.route) }} ·
          <span :class="{ 'verification-label': result.route.destination.verification_status !== 'officially_verified' }">{{ status(result.route.destination.verification_status) }}</span></p>
        <p>{{ formatDistance(result.route.distance_m) }} ·
          <template v-if="mode === 'walking'">{{ tr(walkingDuration(result.route.duration_s)) }}</template>
          <template v-else>{{ tr('{minutes} min {seconds} s', { minutes: Math.floor(result.route.duration_s / 60), seconds: Math.round(result.route.duration_s % 60) }) }}</template> ·
          {{ tr('Estimated arrival') }} {{ formatUtc(result.route.estimated_arrival_time) }}</p>
        <p v-if="roadTypesText(result.route.route_summary)" class="route-roads">{{ roadTypesText(result.route.route_summary) }}</p>
        <p v-if="closestFireText(result.route.route_summary) || destinationFireText(result.route.route_summary)" class="route-fire-distance">
          {{ [closestFireText(result.route.route_summary), destinationFireText(result.route.route_summary)].filter(Boolean).join(' · ') }}</p>
      </template>
      <p v-if="result.route.origin_attachment_m !== undefined">{{ attachmentText(result.route.origin_attachment_m) }}</p>
      <button v-if="result.route.status === 'route_found' || hasBlockers" type="button" @click="emit('showMap')">
        {{ hasBlockers ? 'Show route and blocked roads' : 'Show route on map' }}
      </button>
      <details v-if="result.route.status === 'route_found' || risk.reasons.length || walkingNotes.length">
        <summary>Details</summary>
        <template v-if="result.route.status === 'route_found'">
          <p v-if="result.route.duration_s > 0">Average route speed · {{ formatAverageSpeed(result.route.distance_m, result.route.duration_s) }}</p>
          <p>{{ speedAssumptions }}</p>
        </template>
        <ul v-if="risk.reasons.length || walkingNotes.length" class="compact-list">
          <li v-for="note in walkingNotes" :key="note" class="walking-note">{{ note }}</li>
          <li v-for="(reason, index) in risk.reasons" :key="index">{{ reason.message }}
            <small v-if="reason.at"> · {{ formatUtc(reason.at) }}</small>
          </li>
        </ul>
      </details>
      <p v-if="!result.explanation" role="status">{{ tr('Comparison details are unavailable for this response.') }}</p>
      <template v-else>
        <p v-if="result.explanation.destination_id">{{ tr('Common destination') }} <code>{{ result.explanation.destination_id }}</code></p>
        <p>{{ tr('Raw margins measure the modeled interval between edge exit and hazard arrival. The search applies the configured margin.') }}</p>
        <article v-for="entry in result.explanation.comparisons" :key="entry.strategy" class="route-result"
          :data-risk="comparisonProblem(entry) ? 'unsafe' : undefined">
          <h3>{{ tr(strategyName[entry.strategy]) }} · {{ status(entry.outcome) }}</h3>
          <p v-if="comparisonProblem(entry)">{{ comparisonProblem(entry) }}</p>
          <dl class="metadata">
            <template v-if="comparisonDistance(entry)">
              <dt>Distance</dt><dd>{{ comparisonDistance(entry) }}</dd>
            </template>
            <template v-if="entry.duration_s !== undefined"><dt>{{ tr('Duration') }}</dt><dd>{{ mode === 'walking' ? '≈ ' : '' }}{{ Math.round(entry.duration_s) }} s</dd></template>
            <template v-if="entry.minimum_time_margin_s !== undefined">
              <dt>{{ tr('Minimum raw margin') }}</dt><dd>{{ Math.round(entry.minimum_time_margin_s) }} s</dd>
            </template>
            <template v-if="entry.first_blocking_constraint">
              <dt>{{ tr('First blocker') }}</dt><dd><code>{{ entry.first_blocking_constraint.code }}</code></dd>
              <dt>{{ tr('Edge') }}</dt><dd><code>{{ entry.first_blocking_constraint.edge_id }}</code></dd>
              <template v-if="entry.first_blocking_constraint.exit_time">
                <dt>{{ tr('Exit time (UTC)') }}</dt><dd>{{ entry.first_blocking_constraint.exit_time }}</dd>
              </template>
              <template v-if="entry.first_blocking_constraint.hazard_arrival_time">
                <dt>{{ tr('Hazard arrival (UTC)') }}</dt><dd>{{ entry.first_blocking_constraint.hazard_arrival_time }}</dd>
              </template>
              <template v-if="entry.first_blocking_constraint.margin_s !== undefined">
                <dt>{{ tr('Configured margin') }}</dt><dd>{{ entry.first_blocking_constraint.margin_s }} s</dd>
              </template>
            </template>
          </dl>
        </article>
      </template>
    </section>
  </section>
</template>

<style scoped>
.mode-switch { display: inline-flex; gap: 0; margin: 0; padding: 0; border: 0; }
.mode-switch legend { float: left; margin-inline-end: .5rem; padding: 0; line-height: 44px; }
.mode-switch label { display: inline-flex; align-items: center; min-height: 44px; padding: 0 1rem; border: 1px solid currentColor; cursor: pointer; }
.mode-switch label + label { border-inline-start: 0; }
.mode-switch label:first-of-type { border-radius: 6px 0 0 6px; }
.mode-switch label:last-of-type { border-radius: 0 6px 6px 0; }
.mode-switch input { position: absolute; opacity: 0; pointer-events: none; }
.mode-switch--on { font-weight: 600; background: rgb(255 255 255 / .12); }
.mode-switch label:focus-within { outline: 2px solid currentColor; outline-offset: 2px; }
.mode-unsupported { font-weight: 600; }
</style>
