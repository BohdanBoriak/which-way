<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, useTemplateRef } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, describeError } from '../api/client'
import { api } from '../api/operations'
import type { Bounds, DecodeAlertResult, EncodeAlertResult } from '../api/types'
import { mockMode } from '../shared/mode'
import { atOffset, formatUtc, fromUtcInput, utcInput } from '../shared/time'

const props = defineProps<{ bounds: Bounds; referenceTime: string; scenarioId: string; incidentId?: string }>()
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
const encoded = shallowRef<{ response: EncodeAlertResult; reference: string }>()
const decoded = shallowRef<{ response: DecodeAlertResult; reference: string }>()
const controller = new AbortController()
const demonstration = { specification_version: '1.2', demonstration_only: true } as const
const router = useRouter()
const decodePanel = useTemplateRef('decode-panel')
const linkField = useTemplateRef('citizen-link')
const copyMessage = ref('')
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

async function run(mode: 'encode' | 'decode') {
  if (busy.value) return
  busy.value = true
  error.value = ''
  copyMessage.value = ''
  if (mode === 'encode') encoded.value = undefined
  decoded.value = undefined
  try {
    const reference_time = fromUtcInput(reference.value)
    if (mode === 'decode') {
      const response = await api.decodeAlert({ ...demonstration, reference_time, encoded_message: payload.value.trim() }, controller.signal)
      if (!controller.signal.aborted) {
        validateDemonstration(response)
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
        validateDemonstration(response)
        if (typeof response.encoded_message !== 'string' || !/^[A-Za-z0-9+/]+={0,2}$/.test(response.encoded_message)) {
          throw new ApiError('Invalid CAMF payload.')
        }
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

function decodeEncoded() {
  if (!encoded.value) return
  reference.value = utcInput(encoded.value.reference)
  payload.value = encoded.value.response.encoded_message
  if (decodePanel.value) decodePanel.value.open = true
  void run('decode')
}

async function copyCitizenLink() {
  if (!citizenUrl.value) return
  try {
    await navigator.clipboard.writeText(citizenUrl.value)
    copyMessage.value = 'Citizen link copied.'
  } catch {
    linkField.value?.focus()
    linkField.value?.select()
    copyMessage.value = 'The link is selected. Use your browser’s copy command.'
  }
}

onBeforeUnmount(() => controller.abort())
</script>

<template>
  <section class="panel">
    <h2>Galileo EWSS</h2>
    <p class="alert-demo-label"><strong>Test / Demonstration only</strong> · Galileo EWSS CAMF Issue 1.2 · Local encoding and decoding</p>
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
        <p>Base64 payload</p>
        <pre class="payload">{{ encoded.response.encoded_message }}</pre>
        <p v-for="warning in encoded.response.validation.warnings" :key="warning">{{ warning }}</p>
        <button type="button" :disabled="busy" @click="decodeEncoded">Decode encoded payload</button>
      </div>
    </details>
    <details ref="decode-panel">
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
    <section v-if="citizenTo && (encoded || decoded)" aria-label="Citizen handoff">
      <h3>Citizen handoff</h3>
      <p>This browser link opens the incident independently of the CAMF payload.</p>
      <label class="field">Citizen link <input ref="citizen-link" :value="citizenUrl" readonly /></label>
      <div class="actions">
        <RouterLink :to="citizenTo" target="_blank" rel="noopener">Open Citizen Interface</RouterLink>
        <button type="button" class="secondary" @click="copyCitizenLink">Copy Citizen link</button>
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
