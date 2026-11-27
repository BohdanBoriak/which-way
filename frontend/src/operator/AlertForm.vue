<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import type { Bounds, DecodeAlertResult, EncodeAlertResult } from '../api/types'
import { mockMode } from '../shared/mode'
import { atOffset, formatUtc, fromUtcInput, utcInput } from '../shared/time'

const props = defineProps<{ bounds: Bounds; referenceTime: string }>()
const [west, south, east, north] = props.bounds
const reference = ref(utcInput(props.referenceTime))
const onset = ref(utcInput(atOffset(props.referenceTime, 900)).slice(0, 16))
const longitude = ref(Number(((west + east) / 2).toFixed(5)))
const latitude = ref(Number(((south + north) / 2).toFixed(5)))
const major = ref(1000)
const minor = ref(750)
const azimuth = ref(0)
const duration = ref(1800)
const payload = ref('')
const busy = ref(false)
const error = ref('')
const encoded = shallowRef<{ response: EncodeAlertResult; reference: string }>()
const decoded = shallowRef<{ response: DecodeAlertResult; reference: string }>()
const controller = new AbortController()
const demonstration = { specification_version: '1.2', demonstration_only: true } as const

async function run(mode: 'encode' | 'decode') {
  if (busy.value) return
  busy.value = true
  error.value = ''
  if (mode === 'encode') encoded.value = undefined
  else decoded.value = undefined
  try {
    const reference_time = fromUtcInput(reference.value)
    if (mode === 'decode') {
      const response = await api.decodeAlert({ ...demonstration, reference_time, encoded_message: payload.value.trim() }, controller.signal)
      if (!controller.signal.aborted) {
        if (response.demonstration_only !== true || response.specification_version !== '1.2') throw new ApiError('Invalid demonstration response.')
        decoded.value = { response, reference: reference_time }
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
        if (response.demonstration_only !== true || response.specification_version !== '1.2') throw new ApiError('Invalid demonstration response.')
        encoded.value = { response, reference: reference_time }
        payload.value = response.encoded_message
      }
    }
  } catch (cause) {
    if (!controller.signal.aborted) error.value = describeError(cause)
  } finally {
    busy.value = false
  }
}

onBeforeUnmount(() => controller.abort())
</script>

<template>
  <section class="panel">
    <h2>Galileo EWSS</h2>
    <p class="demo-label">CAMF Issue 1.2 · Local demonstration only</p>
    <p v-if="mockMode">The contract fixtures cover an encode request and an invalid decode. A verified CAMF payload is pending.</p>
    <label class="field">CAMF reference time (UTC)
      <input v-model="reference" form="encode-alert" type="datetime-local" step="1" required />
    </label>
    <details>
      <summary>Encode demonstration message</summary>
      <form id="encode-alert" class="form-stack" @submit.prevent="run('encode')">
        <div class="field-pair">
          <label class="field">Center longitude <input v-model.number="longitude" type="number" min="-180" max="180" step="any" required /></label>
          <label class="field">Center latitude <input v-model.number="latitude" type="number" min="-90" max="90" step="any" required /></label>
          <label class="field">Semi-major axis (m) <input v-model.number="major" type="number" min="0.01" step="any" required /></label>
          <label class="field">Semi-minor axis (m) <input v-model.number="minor" type="number" min="0.01" step="any" required /></label>
          <label class="field">Azimuth (° from east) <input v-model.number="azimuth" type="number" min="-90" max="89.999999" step="any" required /></label>
          <label class="field">Duration (s) <input v-model.number="duration" type="number" min="1" max="86399" required /></label>
        </div>
        <label class="field">Onset time (UTC) <input v-model="onset" type="datetime-local" step="60" required /></label>
        <p>Wildfire · Evacuate · Demonstration only</p>
        <button :disabled="busy" type="submit">Encode</button>
      </form>
      <div v-if="encoded" role="status">
        <p>Demonstration only · CAMF {{ encoded.response.specification_version }} · {{ formatUtc(encoded.reference) }}</p>
        <pre class="payload">{{ encoded.response.encoded_message }}</pre>
        <p v-for="warning in encoded.response.validation.warnings" :key="warning">{{ warning }}</p>
      </div>
    </details>
    <details>
      <summary>Decode demonstration message</summary>
      <form class="form-stack" @submit.prevent="run('decode')">
        <label class="field">Base64 payload <textarea v-model="payload" rows="2" required /></label>
        <button v-if="mockMode" type="button" :disabled="busy" @click="payload = 'AA=='">Use invalid test payload</button>
        <button type="submit" :disabled="busy">Decode</button>
      </form>
      <div v-if="decoded" role="status">
        <p>Demonstration only · CAMF {{ decoded.response.specification_version }} · {{ formatUtc(decoded.reference) }}</p>
        <dl class="metadata">
          <dt>Hazard</dt><dd>{{ decoded.response.alert.hazard_type }}</dd>
          <dt>Onset</dt><dd>{{ formatUtc(decoded.response.alert.onset_time) }}</dd>
          <dt>Duration band</dt><dd>{{ decoded.response.alert.duration_band.replaceAll('_', ' ') }}</dd>
          <dt>Action</dt><dd>{{ decoded.response.alert.recommended_action }}</dd>
          <dt>Center</dt><dd>{{ decoded.response.alert.area.center.coordinates.join(', ') }}</dd>
          <dt>Ellipse</dt><dd>{{ decoded.response.alert.area.semi_major_axis_m }} × {{ decoded.response.alert.area.semi_minor_axis_m }} m · {{ decoded.response.alert.area.azimuth_deg }}°</dd>
        </dl>
        <p v-for="warning in decoded.response.validation.warnings" :key="warning">{{ warning }}</p>
      </div>
    </details>
    <p v-if="error" class="error-message" role="alert">{{ error }}</p>
  </section>
</template>
