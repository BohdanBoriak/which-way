<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import { eligibleDestination, validPosition, verifyRouteDestination } from '../api/routeResult'
import type { ComparedRoutes, LineString, RouteRequest, ScenarioDetail } from '../api/types'
import { forecastDestinations, type ForecastData } from '../map/artifacts'
import { frameForDeparture } from '../map/forecastFrame'
import StatusMessage from '../shared/StatusMessage.vue'
import { mockMode } from '../shared/mode'
import { atOffset, fromUtcInput, utcInput } from '../shared/time'

const props = defineProps<{ forecast: ForecastData; scenario: ScenarioDetail }>()
const emit = defineEmits<{ route: [geometry: LineString | undefined, departure?: string]; showMap: [] }>()
const manifest = props.forecast.manifest
const preview = manifest.schema_version === '1.1'
const publishedDestinations = forecastDestinations(props.forecast)
const destinations = publishedDestinations.filter((item) => eligibleDestination(item, manifest.scenario_type))
const start = props.scenario.demonstration_start_positions[0]?.position.coordinates
const longitude = ref<number | string>(start?.[0] ?? '')
const latitude = ref<number | string>(start?.[1] ?? '')
const destination = ref(destinations.find(({ destination_id }) => destination_id === 'destination_demo_01')?.destination_id
  ?? destinations[0]?.destination_id ?? '')
const departure = ref(utcInput(atOffset(manifest.forecast_reference_time, mockMode ? Math.min(300, manifest.forecast_horizon_s) : 0)))
const busy = ref(false)
const error = ref('')
const result = shallowRef<ComparedRoutes>()
let pending: AbortController | undefined
const geometry = computed(() => result.value?.route.status === 'route_found' ? result.value.route.geometry : undefined)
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
  if (busy.value || !destination.value) return
  clear()
  const controller = pending = new AbortController()
  busy.value = true
  try {
    const coordinates = [longitude.value, latitude.value]
    if (!validPosition(coordinates)) throw new ApiError('Enter valid origin coordinates.')
    const request: RouteRequest = {
      incident_id: manifest.incident_id, forecast_id: manifest.forecast_id,
      origin: { type: 'Point', coordinates }, destination_id: destination.value,
      departure_time: fromUtcInput(departure.value), travel_mode: 'driving',
    }
    const answer = preview ? await api.compareRoutes(request, controller.signal)
      : { route: await api.route(request, controller.signal) }
    if (!controller.signal.aborted) {
      verifyRouteDestination(answer.route, manifest.scenario_type, publishedDestinations)
      if (answer.route.status === 'route_found' && (frameForDeparture(manifest, request.departure_time) === undefined
        || frameForDeparture(manifest, answer.route.estimated_arrival_time) === undefined)) {
        throw new ApiError('The route falls outside the published forecast window.')
      }
      result.value = answer
      emit('route', geometry.value, request.departure_time)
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

watch([longitude, latitude, destination, departure], clear, { flush: 'sync' })
onBeforeUnmount(clear)
</script>

<template>
  <section class="panel">
    <h2>Route comparison</h2>
    <p>Driving · forecast <code>{{ manifest.forecast_id }}</code> · {{ manifest.scenario_type }}</p>
    <p v-if="!preview">This forecast supports the standard Adaptive result. Comparisons require the Manifest 1.1 preview.</p>
    <p v-if="!destinations.length" role="status">This forecast has no eligible destination for comparison.</p>
    <form v-else class="form-stack" @submit.prevent="submit">
      <div class="field-pair">
        <label class="field">Origin longitude <input v-model.number="longitude" type="number" min="-180" max="180" step="any" required /></label>
        <label class="field">Origin latitude <input v-model.number="latitude" type="number" min="-90" max="90" step="any" required /></label>
      </div>
      <label class="field">Destination
        <select v-model="destination" required>
          <option v-for="item in destinations" :key="item.destination_id" :value="item.destination_id">
            {{ item.name }} · {{ item.destination_id }}
          </option>
        </select>
      </label>
      <label class="field">Departure (model UTC) <input v-model="departure" type="datetime-local" step="1" required /></label>
      <div><button type="submit" :disabled="busy">{{ preview ? 'Compare routes' : 'Evaluate Adaptive route' }}</button></div>
    </form>
    <StatusMessage :loading="busy" :error="error" />
    <section v-if="result" class="route-result">
      <h3>Adaptive Routing result · {{ result.route.status }}</h3>
      <template v-if="result.route.status === 'route_found'">
        <p>{{ result.route.distance_m }} m · {{ result.route.duration_s }} s · Estimated arrival {{ result.route.estimated_arrival_time }}</p>
        <button type="button" @click="emit('showMap')">Show Adaptive route on map</button>
      </template>
      <p v-else>{{ result.route.reason }}</p>
      <ul v-if="result.route.warnings.length" class="compact-list">
        <li v-for="warning in result.route.warnings" :key="warning">{{ warning }}</li>
      </ul>
      <p v-if="!result.explanation" role="status">Comparison details are unavailable for this response.</p>
      <template v-else>
        <p v-if="result.explanation.destination_id">Common destination <code>{{ result.explanation.destination_id }}</code></p>
        <p>Raw margins measure the modeled interval between edge exit and hazard arrival. The search applies the configured margin.</p>
        <article v-for="entry in result.explanation.comparisons" :key="entry.strategy" class="route-result">
          <h3>{{ strategyName[entry.strategy] }} · {{ entry.outcome }}</h3>
          <dl class="metadata">
            <template v-if="entry.duration_s !== undefined"><dt>Duration</dt><dd>{{ entry.duration_s }} s</dd></template>
            <template v-if="entry.minimum_time_margin_s !== undefined">
              <dt>Minimum raw margin</dt><dd>{{ entry.minimum_time_margin_s }} s</dd>
            </template>
            <template v-if="entry.first_blocking_constraint">
              <dt>First blocker</dt><dd><code>{{ entry.first_blocking_constraint.code }}</code></dd>
              <dt>Edge</dt><dd><code>{{ entry.first_blocking_constraint.edge_id }}</code></dd>
              <template v-if="entry.first_blocking_constraint.exit_time">
                <dt>Exit time (UTC)</dt><dd>{{ entry.first_blocking_constraint.exit_time }}</dd>
              </template>
              <template v-if="entry.first_blocking_constraint.hazard_arrival_time">
                <dt>Hazard arrival (UTC)</dt><dd>{{ entry.first_blocking_constraint.hazard_arrival_time }}</dd>
              </template>
              <template v-if="entry.first_blocking_constraint.margin_s !== undefined">
                <dt>Configured margin</dt><dd>{{ entry.first_blocking_constraint.margin_s }} s</dd>
              </template>
            </template>
          </dl>
        </article>
      </template>
    </section>
  </section>
</template>
