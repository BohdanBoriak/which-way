<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, useTemplateRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import { validPosition } from '../api/routeResult'
import type { Bounds, DecodeAlertResult, EncodeAlertResult } from '../api/types'
import type { ForecastData } from '../map/artifacts'
import { alertDuration, alertFrameOffset, fitEllipse, hazardVertices, minuteOnset } from './alertEllipse'
import { mockMode } from '../shared/mode'
import { atOffset, formatUtc, fromUtcInput, utcInput } from '../shared/time'
import { tr } from '../shared/locale'

const props = defineProps<{
  bounds: Bounds; referenceTime: string; scenarioId: string; incidentId?: string; forecast?: ForecastData; offset?: number
}>()
const [west, south, east, north] = props.bounds
const demoScenario = props.scenarioId === 'scenario_demo_01'
const reference = ref(utcInput(props.referenceTime))
const onset = ref(utcInput(atOffset(props.referenceTime, 900)).slice(0, 16))
const longitude = ref(demoScenario ? 24.018 : Number(((west + east) / 2).toFixed(5)))
const latitude = ref(demoScenario ? 49.026 : Number(((south + north) / 2).toFixed(5)))
const major = ref(1000)
const minor = ref(750)
const azimuth = ref(0)
const duration = ref(1800)
const payload = ref('')
const busy = ref(false)
const error = ref('')
const encoded = shallowRef<{ response: EncodeAlertResult; reference: string; onset: string; duration: number }>()
const decoded = shallowRef<{ response: DecodeAlertResult; reference: string; matchesEncoded: boolean }>()
let pending: { controller: AbortController; mode: 'encode' | 'decode' } | undefined
const demonstration = { specification_version: '1.2', demonstration_only: true } as const
const router = useRouter()
const decodePanel = useTemplateRef('decode-panel')
const linkField = useTemplateRef('citizen-link')
const copyMessage = ref('')
const prefillMessage = ref('')
const citizenTo = computed(() => props.incidentId && /^[A-Za-z0-9_-]+$/.test(props.incidentId)
  ? { name: 'citizen', query: { incident_id: props.incidentId } } : undefined)
const citizenUrl = computed(() => citizenTo.value
  ? new URL(router.resolve(citizenTo.value).href, window.location.origin).href : '')

function validateDemonstration(response: EncodeAlertResult | DecodeAlertResult) {
  if (response?.demonstration_only !== true || response.specification_version !== '1.2'
    || response.validation?.status !== 'valid' || !Array.isArray(response.validation.warnings)
    || !response.validation.warnings.every((warning) => typeof warning === 'string')) {
    throw new ApiError('Invalid demonstration response.')
  }
}

function validatePayload(value: string) {
  try {
    const bytes = atob(value)
    if (bytes.length === 16 && btoa(bytes) === value && (bytes.charCodeAt(15) & 63) === 0) return
  } catch { /* Invalid Base64. */ }
  throw new ApiError('Invalid CAMF payload.')
}

function validateDecoded(response: DecodeAlertResult) {
  validateDemonstration(response)
  const alert = response.alert
  const area = alert?.area
  if (alert?.hazard_type !== 'wildfire' || alert.recommended_action !== 'evacuate'
    || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00(?:\.0+)?Z$/.test(alert.onset_time) || !Number.isFinite(Date.parse(alert.onset_time))
    || utcInput(new Date(alert.onset_time).toISOString()) !== utcInput(alert.onset_time)
    || !['unknown', 'under_6_hours', 'between_6_and_12_hours', 'between_12_and_24_hours'].includes(alert.duration_band)
    || area?.center?.type !== 'Point' || !validPosition(area.center.coordinates)
    || !Number.isFinite(area.semi_major_axis_m) || !Number.isFinite(area.semi_minor_axis_m)
    || area.semi_minor_axis_m <= 0 || area.semi_major_axis_m < area.semi_minor_axis_m
    || !Number.isFinite(area.azimuth_deg) || area.azimuth_deg < -90 || area.azimuth_deg >= 90) {
    throw new ApiError('Invalid decoded demonstration alert.')
  }
}

function clearDecoded() {
  decoded.value = undefined
  copyMessage.value = ''
}

function cancel() {
  pending?.controller.abort()
  pending = undefined
  busy.value = false
}

async function run(mode: 'encode' | 'decode') {
  if (busy.value) return
  const controller = new AbortController()
  pending = { controller, mode }
  busy.value = true
  error.value = ''
  clearDecoded()
  if (mode === 'encode') encoded.value = undefined
  try {
    const reference_time = fromUtcInput(reference.value)
    if (mode === 'decode') {
      const encoded_message = payload.value.trim()
      const previous = encoded.value
      const matchesEncoded = previous?.reference === reference_time && previous.response.encoded_message === encoded_message
      const response = await api.decodeAlert({ ...demonstration, reference_time, encoded_message }, controller.signal)
      if (!controller.signal.aborted) {
        validateDecoded(response)
        if (matchesEncoded) {
          const band = previous.duration < 21600 ? 'under_6_hours'
            : previous.duration < 43200 ? 'between_6_and_12_hours' : 'between_12_and_24_hours'
          if (Date.parse(response.alert.onset_time) !== Date.parse(previous.onset) || response.alert.duration_band !== band) {
            throw new ApiError('The decoded time or duration band does not match the encoded demonstration.')
          }
        }
        decoded.value = { response, reference: reference_time, matchesEncoded }
      }
    } else {
      if (major.value < minor.value) throw new ApiError('The major axis must be at least as long as the minor axis.')
      if ([21600, 43200].includes(duration.value)) throw new ApiError('The selected duration is on an unsupported CAMF band boundary.')
      const onset_time = fromUtcInput(onset.value)
      const response = await api.encodeAlert({
        ...demonstration, reference_time,
        alert: {
          hazard_type: 'wildfire', recommended_action: 'evacuate', onset_time, duration_s: duration.value,
          area: {
            center: { type: 'Point', coordinates: [longitude.value, latitude.value] },
            semi_major_axis_m: major.value, semi_minor_axis_m: minor.value, azimuth_deg: azimuth.value,
          },
        },
      }, controller.signal)
      if (!controller.signal.aborted) {
        validateDemonstration(response)
        validatePayload(response.encoded_message)
        encoded.value = { response, reference: reference_time, onset: onset_time, duration: duration.value }
        payload.value = response.encoded_message
      }
    }
  } catch (cause) {
    if (!controller.signal.aborted) error.value = describeError(cause)
  } finally {
    if (pending?.controller === controller) pending = undefined
    if (!controller.signal.aborted) busy.value = false
  }
}

function decodeEncoded() {
  if (!encoded.value) return
  payload.value = encoded.value.response.encoded_message
  if (decodePanel.value) decodePanel.value.open = true
  void run('decode')
}

function prefillFromForecast() {
  const data = props.forecast
  if (!data) return
  const manifest = data.manifest
  const through = alertFrameOffset(data, props.offset ?? 0)
  const ellipse = fitEllipse(hazardVertices(data, through))
  if (!ellipse) {
    prefillMessage.value = tr('The forecast has no hazard polygons up to this frame.')
    return
  }
  reference.value = utcInput(manifest.forecast_reference_time)
  onset.value = utcInput(minuteOnset(manifest.forecast_reference_time)).slice(0, 16)
  longitude.value = ellipse.center[0]
  latitude.value = ellipse.center[1]
  major.value = ellipse.semi_major_axis_m
  minor.value = ellipse.semi_minor_axis_m
  azimuth.value = ellipse.azimuth_deg
  duration.value = alertDuration(manifest.forecast_horizon_s)
  prefillMessage.value = tr('Ellipse covers forecast polygons through {time}. Check before encoding.', {
    time: formatUtc(atOffset(manifest.forecast_reference_time, through)),
  })
}

async function copyCitizenLink() {
  const verified = decoded.value
  if (!verified?.matchesEncoded || !citizenUrl.value) return
  try {
    await navigator.clipboard.writeText(citizenUrl.value)
    if (decoded.value !== verified) return
    copyMessage.value = tr('Citizen link copied.')
  } catch {
    if (decoded.value !== verified) return
    linkField.value?.focus()
    linkField.value?.select()
    copyMessage.value = tr('The link is selected. Use your browser’s copy command.')
  }
}

watch([reference, onset, longitude, latitude, major, minor, azimuth, duration,
  () => props.incidentId, () => props.scenarioId, () => props.referenceTime, () => props.bounds], () => {
  cancel()
  encoded.value = undefined
  payload.value = ''
  clearDecoded()
  error.value = ''
}, { flush: 'sync' })
watch(payload, () => {
  if (pending?.mode === 'decode') cancel()
  clearDecoded()
  error.value = ''
}, { flush: 'sync' })
onBeforeUnmount(cancel)
</script>

<template>
  <section class="panel">
    <h2>Galileo EWSS</h2>
    <p class="alert-demo-label"><strong>{{ tr('Test / Demonstration only') }}</strong> · Galileo EWSS CAMF Issue 1.2 · {{ tr('Local encoding and decoding') }}</p>
    <p v-if="mockMode">{{ tr('The contract fixtures cover an encode request and an invalid decode. A verified CAMF payload is pending.') }}</p>
    <label class="field">{{ tr('CAMF reference time (UTC)') }}
      <input v-model="reference" form="encode-alert" type="datetime-local" step="1" required />
    </label>
    <details>
      <summary>{{ tr('Encode demonstration message') }}</summary>
      <div v-if="forecast" class="actions">
        <button type="button" class="secondary" :disabled="busy" @click="prefillFromForecast">{{ tr('Prefill from current forecast') }}</button>
      </div>
      <p v-if="prefillMessage" role="status">{{ prefillMessage }}</p>
      <form id="encode-alert" class="form-stack" @submit.prevent="run('encode')">
        <div class="field-pair">
          <label class="field">{{ tr('Center longitude') }} <input v-model.number="longitude" type="number" min="-180" max="180" step="any" required /></label>
          <label class="field">{{ tr('Center latitude') }} <input v-model.number="latitude" type="number" min="-90" max="90" step="any" required /></label>
          <label class="field">{{ tr('Semi-major axis (m)') }} <input v-model.number="major" type="number" min="0.01" step="any" required /></label>
          <label class="field">{{ tr('Semi-minor axis (m)') }} <input v-model.number="minor" type="number" min="0.01" step="any" required /></label>
          <label class="field">{{ tr('Azimuth (° from east)') }} <input v-model.number="azimuth" type="number" min="-90" max="89.999999" step="any" required /></label>
          <label class="field">{{ tr('Duration (s)') }} <input v-model.number="duration" type="number" min="1" max="86399" required /></label>
        </div>
        <label class="field">{{ tr('Onset time (UTC)') }} <input v-model="onset" type="datetime-local" step="60" required /></label>
        <p>{{ tr('Wildfire · Evacuate · Demonstration only') }}</p>
        <button :disabled="busy" type="submit">{{ tr('Encode') }}</button>
      </form>
      <div v-if="encoded" role="status">
        <p>{{ tr('Demonstration only') }} · CAMF {{ encoded.response.specification_version }} · {{ formatUtc(encoded.reference) }}</p>
        <p>{{ tr('Base64 payload') }}</p>
        <pre class="payload">{{ encoded.response.encoded_message }}</pre>
        <p v-for="warning in encoded.response.validation.warnings" :key="warning">{{ warning }}</p>
        <button type="button" :disabled="busy" @click="decodeEncoded">{{ tr('Decode encoded payload') }}</button>
      </div>
    </details>
    <details ref="decode-panel">
      <summary>{{ tr('Decode demonstration message') }}</summary>
      <form class="form-stack" @submit.prevent="run('decode')">
        <label class="field">{{ tr('Base64 payload') }} <textarea v-model="payload" rows="2" required /></label>
        <button v-if="mockMode" type="button" :disabled="busy" @click="payload = 'AA=='">{{ tr('Use invalid test payload') }}</button>
        <button type="submit" :disabled="busy">{{ tr('Decode') }}</button>
      </form>
      <div v-if="decoded" role="status">
        <p>{{ tr('Demonstration only') }} · CAMF {{ decoded.response.specification_version }} · {{ formatUtc(decoded.reference) }}</p>
        <dl class="metadata">
          <dt>{{ tr('Hazard') }}</dt><dd>{{ decoded.response.alert.hazard_type }}</dd>
          <dt>{{ tr('Onset') }}</dt><dd>{{ formatUtc(decoded.response.alert.onset_time) }}</dd>
          <dt>{{ tr('Duration band') }}</dt><dd>{{ decoded.response.alert.duration_band.replaceAll('_', ' ') }}</dd>
          <dt>{{ tr('Action') }}</dt><dd>{{ decoded.response.alert.recommended_action }}</dd>
          <dt>{{ tr('Center') }}</dt><dd>{{ decoded.response.alert.area.center.coordinates.join(', ') }}</dd>
          <dt>{{ tr('Ellipse') }}</dt><dd>{{ decoded.response.alert.area.semi_major_axis_m }} × {{ decoded.response.alert.area.semi_minor_axis_m }} m · {{ decoded.response.alert.area.azimuth_deg }}°</dd>
        </dl>
        <p v-for="warning in decoded.response.validation.warnings" :key="warning">{{ warning }}</p>
      </div>
    </details>
    <section v-if="citizenTo && decoded?.matchesEncoded" :aria-label="tr('Citizen handoff')">
      <h3>{{ tr('Citizen handoff') }}</h3>
      <p>{{ tr('CAMF round trip verified. This browser link opens the incident independently of the CAMF payload.') }}</p>
      <label class="field">{{ tr('Citizen link') }} <input ref="citizen-link" :value="citizenUrl" readonly /></label>
      <div class="actions">
        <RouterLink :to="citizenTo" target="_blank" rel="noopener">{{ tr('Open Citizen Interface') }}</RouterLink>
        <button type="button" class="secondary" @click="copyCitizenLink">{{ tr('Copy Citizen link') }}</button>
      </div>
      <p v-if="copyMessage" role="status">{{ copyMessage }}</p>
    </section>
    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.alert-demo-label { color: #ffda73; }
.field + .actions { margin-top: .5rem; }
</style>
