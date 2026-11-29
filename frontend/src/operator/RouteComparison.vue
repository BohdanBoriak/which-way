<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import { validPosition } from '../api/routeResult'
import type { ComparedRoutes, RouteRequest, ScenarioDetail } from '../api/types'
import { comparisonProblem, riskLabels, riskSummary, routeRisk } from '../api/routeRisk'
import { forecastDestinations, type ForecastData } from '../map/artifacts'
import { frameForDeparture } from '../map/forecastFrame'
import StatusMessage from '../shared/StatusMessage.vue'
import { tr } from '../shared/locale'
import { operatorDestinations, verifyOperatorDestination } from './routeDestination'
import { mockMode } from '../shared/mode'
import { atOffset, formatUtc, fromUtcInput, utcInput } from '../shared/time'

const props = defineProps<{ forecast: ForecastData; scenario: ScenarioDetail }>()
const emit = defineEmits<{ route: [result: ComparedRoutes | undefined, departure?: string]; showMap: [] }>()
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
let pending: AbortController | undefined
const risk = computed(() => result.value && routeRisk(result.value.route))
const hasBlockers = computed(() => result.value?.explanation?.comparisons.some(({ first_blocking_constraint }) => first_blocking_constraint))
const strategyName = { fastest: 'Fastest', static: 'Static', adaptive: 'Adaptive' } as const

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
    const request: RouteRequest = {
      incident_id: manifest.incident_id, forecast_id: manifest.forecast_id,
      origin: { type: 'Point', coordinates },
      departure_time: fromUtcInput(departure.value), travel_mode: 'driving',
    }
    if (destination.value) request.destination_id = destination.value
    const answer = preview ? await api.compareRoutes(request, controller.signal)
      : { route: await api.route(request, controller.signal) }
    if (!controller.signal.aborted) {
      verifyOperatorDestination(answer.route, destinations)
      if (answer.route.status === 'route_found' && (frameForDeparture(manifest, request.departure_time) === undefined
        || frameForDeparture(manifest, answer.route.estimated_arrival_time) === undefined)) {
        throw new ApiError('The route falls outside the published forecast window.')
      }
      result.value = answer
      emit('route', answer, request.departure_time)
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

watch([startId, longitude, latitude, destination, departure], clear, { flush: 'sync' })
onBeforeUnmount(clear)
</script>

<template>
  <section class="panel">
    <h2>{{ tr('Route comparison') }}</h2>
    <p>{{ tr('Driving · forecast') }} <code>{{ manifest.forecast_id }}</code> · {{ manifest.scenario_type }}</p>
    <p v-if="!preview">{{ tr('This forecast supports the standard Adaptive result. Comparisons require the Manifest 1.1 preview.') }}</p>
    <p v-if="synthetic && !destinations.length" role="status">{{ tr('This forecast has no eligible destination for comparison.') }}</p>
    <form v-else class="form-stack" @submit.prevent="submit">
      <label v-if="starts.length" class="field">{{ tr('Starting point (road graph node)') }}
        <select v-model="startId">
          <option v-for="item in starts" :key="item.id" :value="item.id">{{ item.name }} · {{ tr('example start point') }}</option>
          <option value="custom">{{ tr('Custom coordinates') }}</option>
        </select>
      </label>
      <small v-if="startId === 'custom'">{{ tr('Custom origins must match a road graph node exactly.') }}</small>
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
      <label class="field">{{ tr('Departure (model UTC)') }} <input v-model="departure" type="datetime-local" step="1" required /></label>
      <div><button type="submit" :disabled="busy">{{ tr(preview ? 'Compare routes' : 'Evaluate Adaptive route') }}</button></div>
    </form>
    <StatusMessage :loading="busy" :error="error" />
    <section v-if="result && risk" class="route-result" :data-risk="risk.level">
      <h3>{{ tr('Adaptive Routing result') }} · {{ status(result.route.status) }}</h3>
      <p><strong>{{ riskLabels[risk.level] }}</strong><template v-if="riskSummary(risk, result.route)"> · {{ riskSummary(risk, result.route) }}</template></p>
      <template v-if="result.route.status === 'route_found'">
        <p>{{ result.route.destination.name }} ·
          <span :class="{ 'verification-label': result.route.destination.verification_status !== 'officially_verified' }">{{ status(result.route.destination.verification_status) }}</span></p>
        <p>{{ (result.route.distance_m / 1000).toFixed(1) }} km ·
          {{ tr('{minutes} min {seconds} s', { minutes: Math.floor(result.route.duration_s / 60), seconds: Math.round(result.route.duration_s % 60) }) }} ·
          {{ tr('Estimated arrival') }} {{ formatUtc(result.route.estimated_arrival_time) }}</p>
      </template>
      <button v-if="result.route.status === 'route_found' || hasBlockers" type="button" @click="emit('showMap')">
        {{ hasBlockers ? 'Show route and blocked roads' : 'Show route on map' }}
      </button>
      <details v-if="risk.reasons.length">
        <summary>Details</summary>
        <ul class="compact-list">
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
            <template v-if="entry.duration_s !== undefined"><dt>{{ tr('Duration') }}</dt><dd>{{ Math.round(entry.duration_s) }} s</dd></template>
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
