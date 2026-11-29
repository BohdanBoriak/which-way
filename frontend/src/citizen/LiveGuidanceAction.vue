<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/client'
import type { Position } from '../api/types'
import { tr } from '../shared/locale'
import { requestLiveGuidance, waitForForecast, type LiveGuidance } from './liveGuidance'
import { savePendingStart } from './queryStart'
import { guidanceText as t, type LiveGuidanceMessage } from './liveGuidanceCopy'

/** One primary action: route away from a live detection, through an existing or a freshly built live forecast. */
const props = defineProps<{ position: Position; incidentId?: string }>()
const router = useRouter()
const working = ref(false)
const message = ref<LiveGuidanceMessage>()
const messageParams = ref<Record<string, string>>({})
const guidance = ref<LiveGuidance>()
let controller: AbortController | undefined

const reasonMessages: Record<string, LiveGuidanceMessage> = {
  busy: 'busy', build_limit: 'limit', forecast_failed: 'failed',
}
const detection = computed(() => {
  const value = guidance.value
  if (!value?.hotspot || value.distanceM === null) return ''
  const time = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short' })
  return t('detection', { distance: (value.distanceM / 1000).toFixed(1), time: time.format(new Date(value.hotspot.observedAt)) })
})
const fallbackLimitations = [
  'Experimental decision-support prototype. Follow official emergency instructions.',
  'A NASA FIRMS hotspot is a heat signal, not a confirmed wildfire or perimeter.',
  'The forecast uses uncalibrated literature spread rates and one model wind value for the whole area.',
  'Destinations are real places that are not verified as safe or open. A route is not a guarantee of safety.',
]

watch(() => props.position, () => {
  controller?.abort()
  working.value = false
  message.value = undefined
  guidance.value = undefined
})
onBeforeUnmount(() => controller?.abort())

// The chosen point is handed over in transient tab state and consumed once by the route view; the URL only names the incident.
function open(incidentId: string) {
  savePendingStart(incidentId, props.position)
  return router.push({ name: 'citizen', query: { incident_id: incidentId } })
}

async function start() {
  if (props.incidentId) return open(props.incidentId)
  controller?.abort()
  const current = controller = new AbortController()
  working.value = true
  message.value = 'building'
  try {
    const result = await requestLiveGuidance(props.position, current.signal)
    if (current.signal.aborted) return
    guidance.value = result
    if (result.status === 'pending' && result.forecastId) {
      message.value = 'waiting'
      const outcome = await waitForForecast(result.forecastId, current.signal)
      if (current.signal.aborted) return
      if (outcome !== 'completed') {
        message.value = outcome === 'failed' ? 'failed' : 'busy'
        return
      }
    } else if (result.status !== 'ready') {
      if (result.status === 'no_nearby_threat' && result.distanceM !== null) {
        messageParams.value = {
          distance: (result.distanceM / 1000).toFixed(1), radius: ((result.threatRadiusM ?? 3000) / 1000).toFixed(1),
        }
        message.value = 'noThreat'
        return
      }
      message.value = result.status === 'no_live_hotspot' ? 'noHotspot' : reasonMessages[result.reason ?? ''] ?? 'unavailable'
      return
    }
    message.value = 'opening'
    await open(result.incidentId as string)
  } catch (error) {
    if (current.signal.aborted) return
    message.value = error instanceof ApiError && error.code === 'live_area_too_large' ? 'tooFar' : 'unavailable'
  } finally {
    if (controller === current) working.value = false
  }
}
</script>

<template>
  <div class="live-guidance">
    <button type="button" class="live-guidance__action" :disabled="working" @click="start">{{ t('action') }}</button>
    <p class="live-guidance__label">{{ t('label') }}</p>
    <p v-if="message" role="status" aria-live="polite">{{ t(message, messageParams) }}</p>
    <p v-if="detection">{{ detection }}</p>
    <details>
      <summary>{{ t('assumptions') }}</summary>
      <ul>
        <li v-for="item in guidance?.limitations.length ? guidance.limitations : fallbackLimitations" :key="item">{{ tr(item) }}</li>
      </ul>
    </details>
  </div>
</template>

<style scoped>
.live-guidance { display: grid; gap: .45rem; }
.live-guidance p { margin: 0; }
.live-guidance__action {
  min-height: 3rem; padding: .7rem 1rem; border-radius: .75rem; border: 1px solid #ffb35c;
  background: #ffb35c; color: #241200; font: inherit; font-weight: 750; cursor: pointer;
}
.live-guidance__action:disabled { opacity: .6; cursor: progress; }
.live-guidance__label { font-size: .85rem; opacity: .85; }
.live-guidance details { font-size: .85rem; }
</style>
