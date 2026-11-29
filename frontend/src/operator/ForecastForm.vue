<script setup lang="ts">
import { tr } from '../shared/locale'
import { computed, ref, watch } from 'vue'
import type { ScenarioDetail, StartForecast } from '../api/types'
import { ApiError, describeError } from '../api/client'
import { mockMode } from '../shared/mode'
import { formatUtc, fromUtcInput, utcInput } from '../shared/time'

const props = defineProps<{ scenario: ScenarioDetail; disabled: boolean }>()
const emit = defineEmits<{ start: [request: StartForecast] }>()
const trainingFixture = !mockMode && props.scenario.scenario_id === 'scenario_demo_01'
const trainingObservation = props.scenario.initial_observations.findIndex(({ observation_id, source_id }) =>
  observation_id === 'observation_demo_01' && source_id === 'source_demo_01')
const observationIndex = ref(props.scenario.initial_observations.length ? String(trainingFixture ? Math.max(0, trainingObservation) : 0)
  : props.scenario.scenario_type === 'synthetic' ? 'synthetic' : '')
const available = computed(() => props.scenario.initial_observations[Number(observationIndex.value)])
const synthetic = props.scenario.scenario_type === 'synthetic'
const observations = props.scenario.initial_observations
const presets = [
  { id: '3600/900', label: '1 h · 15 min frames', horizon: 3600, step: 900 },
  { id: '10800/1800', label: '3 h · 30 min frames', horizon: 10800, step: 1800 },
  { id: '21600/1800', label: '6 h · 30 min frames', horizon: 21600, step: 1800 },
] as const
const preset = ref(synthetic ? (trainingFixture ? '3600/900' : 'custom') : '10800/1800')
const horizon = ref(trainingFixture || !synthetic ? (synthetic ? 3600 : 10800) : 1800)
const step = ref(synthetic ? 900 : 1800)
watch(preset, (id) => {
  const chosen = presets.find((item) => item.id === id)
  if (chosen) {
    horizon.value = chosen.horizon
    step.value = chosen.step
  }
})
/** Earliest reference time a catalog observation supports: both observed and available. */
function earliestReference(index: string) {
  const observation = observations[Number(index)]
  if (!observation) return props.scenario.reference_time
  return new Date(Math.max(Date.parse(observation.observed_at), Date.parse(observation.received_at))).toISOString()
}
const reference = ref(utcInput(synthetic ? props.scenario.reference_time : earliestReference(observationIndex.value)))
watch(observationIndex, (index) => {
  if (!synthetic) reference.value = utcInput(earliestReference(index))
})
const sourceName = (id: string) => props.scenario.data_sources.find(({ source_id }) => source_id === id)?.name ?? id
const [west, south, east, north] = props.scenario.bounds
const longitude = ref(Number(((west + east) / 2).toFixed(5)))
const latitude = ref(Number(((south + north) / 2).toFixed(5)))
const ignitionTime = ref(reference.value)
const overrideWeather = ref(false)
const windSpeed = ref(3)
const windFrom = ref(270)
const error = ref('')

function submit() {
  error.value = ''
  try {
    const forecast_reference_time = fromUtcInput(reference.value)
    if (!(Number.isInteger(horizon.value) && Number.isInteger(step.value) && step.value > 0
      && horizon.value > 0 && horizon.value % step.value === 0)) throw new ApiError('The positive step must divide the horizon.')
    let initial_observation: StartForecast['initial_observation']
    if (available.value) {
      const { observation_id, source_id, observed_at, received_at } = available.value
      if (Date.parse(forecast_reference_time) < Math.max(Date.parse(observed_at), Date.parse(received_at))) {
        throw new ApiError('Reference time must be at or after observation and input availability.')
      }
      initial_observation = { kind: 'catalog_observation', observation_id, source_id }
    } else if (observationIndex.value === 'synthetic' && props.scenario.scenario_type === 'synthetic') {
      const observed_at = fromUtcInput(ignitionTime.value)
      if (Date.parse(observed_at) > Date.parse(forecast_reference_time)) {
        throw new ApiError('The synthetic ignition cannot occur after the reference time.')
      }
      initial_observation = {
        kind: 'synthetic_ignition', observed_at,
        position: { type: 'Point', coordinates: [longitude.value, latitude.value] },
      }
    } else {
      throw new ApiError('Select an available observation.')
    }
    const request: StartForecast = {
      initial_observation, forecast_reference_time, forecast_horizon_s: horizon.value, forecast_step_s: step.value,
    }
    if (overrideWeather.value && props.scenario.scenario_type === 'synthetic') {
      request.demo_weather_override = {
        demonstration_only: true, wind_speed_m_s: windSpeed.value, wind_from_deg: windFrom.value,
      }
    }
    emit('start', request)
  } catch (cause) {
    error.value = describeError(cause)
  }
}
</script>

<template>
  <form class="form-stack" @submit.prevent="submit">
    <label class="field">{{ tr('Initial observation') }}
      <select v-model="observationIndex" required>
        <option v-if="!scenario.initial_observations.length" value="" disabled>{{ tr('No catalog observations') }}</option>
        <option v-for="(observation, index) in scenario.initial_observations" :key="`${observation.source_id}/${observation.observation_id}`" :value="String(index)">
          {{ observation.observation_id }} · {{ sourceName(observation.source_id) }}
        </option>
        <option v-if="synthetic" value="synthetic">{{ tr('Synthetic ignition') }}</option>
      </select>
    </label>
    <small v-if="available">
      {{ sourceName(available.source_id) }} · {{ tr('observed') }} {{ formatUtc(available.observed_at) }}
      · {{ tr('available') }} {{ formatUtc(available.received_at) }}
    </small>
    <small v-if="!synthetic">{{ tr('Recorded observations only. Synthetic ignition and weather override are available in training scenarios.') }}</small>
    <template v-if="observationIndex === 'synthetic' && scenario.scenario_type === 'synthetic'">
      <div class="field-pair">
        <label class="field">{{ tr('Longitude') }} <input v-model.number="longitude" type="number" min="-180" max="180" step="any" required /></label>
        <label class="field">{{ tr('Latitude') }} <input v-model.number="latitude" type="number" min="-90" max="90" step="any" required /></label>
      </div>
      <label class="field">{{ tr('Ignition time (UTC)') }} <input v-model="ignitionTime" type="datetime-local" step="1" required /></label>
    </template>
    <label class="field">{{ tr('Forecast reference time (UTC)') }} <input v-model="reference" type="datetime-local" step="1" required /></label>
    <small v-if="available">{{ tr('Earliest allowed: {time}', { time: formatUtc(earliestReference(observationIndex)) }) }}</small>
    <label class="field">{{ tr('Forecast window') }}
      <select v-model="preset">
        <option v-for="item in presets" :key="item.id" :value="item.id">{{ tr(item.label) }}</option>
        <option value="custom">{{ tr('Custom') }}</option>
      </select>
    </label>
    <div v-if="preset === 'custom'" class="field-pair">
      <label class="field">{{ tr('Horizon (s)') }} <input v-model.number="horizon" type="number" min="1" step="1" required /></label>
      <label class="field">{{ tr('Frame step (s)') }} <input v-model.number="step" type="number" min="1" step="1" required /></label>
    </div>
    <template v-if="scenario.scenario_type === 'synthetic'">
      <label><input v-model="overrideWeather" type="checkbox" /> {{ tr('Override training weather') }}</label>
      <div v-if="overrideWeather" class="field-pair">
        <label class="field">{{ tr('Wind speed (m/s)') }} <input v-model.number="windSpeed" type="number" min="0" step="any" required /></label>
        <label class="field">{{ tr('Wind from (°)') }} <input v-model.number="windFrom" type="number" min="0" max="359.999999" step="any" required /></label>
      </div>
    </template>
    <p v-if="error" class="error-message" role="alert">{{ tr(error) }}</p>
    <button type="submit" :disabled="disabled || (!scenario.initial_observations.length && scenario.scenario_type !== 'synthetic')">
      {{ tr('Run forecast') }}
    </button>
  </form>
</template>
