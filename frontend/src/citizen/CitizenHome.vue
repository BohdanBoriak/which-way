<script setup lang="ts">
import { tr } from '../shared/locale'
import MapDialog from '../shared/MapDialog.vue'
import ProjectMenu from '../shared/ProjectMenu.vue'
import { computed, defineAsyncComponent, defineComponent, h, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue'
import { validPosition } from '../api/routeResult'
import type { Position } from '../api/types'
import {
  BrowserLocationError, locationAvailability, preferredMapAccuracy, quickMapPosition, readBrowserLocation,
  type BrowserLocationIssue, type LocationSelection,
} from './browserLocation'
import { assessLocation, type LocationAssessment } from './locationAssessment'
import LiveGuidanceAction from './LiveGuidanceAction.vue'
import ManualCoordinates from './ManualCoordinates.vue'
import { THREAT_RADIUS_M, withinThreatRadius } from './liveGuidance'
import { guidanceText } from './liveGuidanceCopy'
import { assessmentCopy, assessmentReasons, homeCopy, locationIssues, observationCopy } from './locationCopy'

const notice = (text: string) => defineComponent({ render: () => h('p', { role: 'status' }, tr(text)) })
// No map at all (map code failed to load, no WebGL, or even the background style failed): offer typed coordinates.
const mapFailed = ref(false)
const LocationMap = defineAsyncComponent({
  loader: () => import('../map/LocationMap.vue').catch((error: unknown) => {
    mapFailed.value = true
    throw error
  }),
  loadingComponent: notice(homeCopy.mapLoading),
  delay: 0,
  errorComponent: notice(homeCopy.mapUnavailable),
})
const enteringCoordinates = ref(false)
const location = ref<LocationSelection>()
const locating = ref(false)
const refinement = ref(false)
const issue = ref<BrowserLocationIssue>()
const mapReady = ref(false)
const details = useTemplateRef('details')
const satelliteStatus = ref('')
const satelliteAttribution = ref<string>()
const selecting = ref(false)
const assessment = ref<LocationAssessment | { status: 'checking' }>()
const assessmentRetry = ref(0)
const status = computed(() => assessmentCopy[assessment.value?.status ?? 'waiting'])
const mapStatus = computed(() => {
  if (selecting.value) return 'Tap the map to place your starting point.'
  if (locating.value) return refinement.value ? homeCopy.refining : homeCopy.obtaining
  if (assessment.value) return status.value.title
  const fallback = mapFailed.value ? homeCopy.enterInstead : homeCopy.chooseInstead
  if (issue.value === 'permission_denied') return `Location permission was denied. ${fallback}`
  if (issue.value) return `Location is unavailable. ${fallback}`
  if (mapFailed.value && !location.value) return homeCopy.mapFailedHint
  return ''
})
const activeHazard = computed(() => assessment.value?.status === 'active_hazard' ? assessment.value : undefined)
const nearby = computed(() => assessment.value?.status === 'nearby_observations' ? assessment.value : undefined)
// False-trigger guard: offer a live route only when a nominal or high confidence detection is within the threat radius.
const nearbyDistances = computed(() => nearby.value?.observations
  .filter((item) => item.confidence !== 'low').map((item) => item.distanceM) ?? [])
const nearbyThreat = computed(() => withinThreatRadius(nearbyDistances.value))
const noThreatNote = computed(() => {
  if (!nearby.value || nearbyThreat.value) return undefined
  // Only low confidence detections: "X km away, beyond 3 km" would contradict a close low confidence point.
  if (!nearbyDistances.value.length) return guidanceText('noHotspot')
  const nearest = Math.min(...nearbyDistances.value)
  return guidanceText('noThreat', { distance: (nearest / 1000).toFixed(1), radius: (THREAT_RADIUS_M / 1000).toFixed(1) })
})
const assessmentReason = computed(() => {
  const result = assessment.value
  return result && 'reason' in result && result.reason && Object.hasOwn(assessmentReasons, result.reason)
    ? assessmentReasons[result.reason] : undefined
})
const lowAccuracy = computed(() => (location.value?.accuracy ?? 0) > preferredMapAccuracy)
const captureTime = computed(() => new Intl.DateTimeFormat('en-GB', {
  dateStyle: 'medium', timeStyle: 'short',
}))
const observationDistance = computed(() => new Intl.NumberFormat('en-GB', {
  style: 'unit', unit: 'meter', maximumFractionDigits: 1,
}))
let request = 0
let mounted = true

async function locate() {
  const current = ++request
  locating.value = true
  refinement.value = false
  selecting.value = false
  issue.value = undefined
  try {
    const quick = await readBrowserLocation(quickMapPosition).catch((error: unknown) => {
      if (error instanceof BrowserLocationError && ['timeout', 'position_unavailable'].includes(error.issue)) return undefined
      throw error
    })
    if (current !== request) return
    if (quick) location.value = quick
    if (quick && quick.accuracy <= preferredMapAccuracy) return
    refinement.value = Boolean(quick)

    try {
      const refined = await readBrowserLocation()
      if (current === request && (!quick || refined.accuracy < quick.accuracy)) location.value = refined
    } catch (error) {
      if (!quick || (error instanceof BrowserLocationError && error.issue === 'permission_denied')) throw error
    }
  } catch (error) {
    if (current === request) issue.value = error instanceof BrowserLocationError ? error.issue : 'position_unavailable'
  } finally {
    if (current === request) locating.value = false
  }
}

function toggleSelection() {
  selecting.value = !selecting.value
  if (selecting.value) {
    request++
    locating.value = false
  }
}

function select(coordinates: Position) {
  if (!validPosition(coordinates)) return
  request++
  locating.value = false
  selecting.value = false
  issue.value = undefined
  enteringCoordinates.value = false
  location.value = { coordinates, source: 'manual', timestamp: Date.now() }
}

function updateSatellite(status: string, attribution?: string) {
  satelliteStatus.value = status
  satelliteAttribution.value = attribution
}

watch([location, assessmentRetry], async ([position], _, onCleanup) => {
  if (!position) {
    assessment.value = undefined
    return
  }
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  assessment.value = { status: 'checking' }
  try {
    const result = await assessLocation(position, controller.signal)
    if (!controller.signal.aborted) assessment.value = result
  } catch {
    if (!controller.signal.aborted) assessment.value = { status: 'unavailable' }
  }
}, { flush: 'sync' })

onMounted(async () => {
  issue.value = locationAvailability()
  if (issue.value || !navigator.permissions) return
  try {
    const permission = await navigator.permissions.query({ name: 'geolocation' })
    if (!mounted || request || selecting.value) return
    // Never trigger the browser prompt on load: only a position the user already allowed is read automatically.
    if (permission.state === 'denied') issue.value = 'permission_denied'
    else if (permission.state === 'granted') void locate()
  } catch {
    // Browsers that do not expose the permission state can still request it from the button.
  }
})
onBeforeUnmount(() => {
  mounted = false
  request++
})
</script>

<template>
  <div class="citizen-home">
    <header class="citizen-home__header">
      <strong><span aria-hidden="true">»</span> WHICH WAY</strong>
      <ProjectMenu :satellite-status="satelliteStatus" :satellite-attribution="satelliteAttribution" />
    </header>
    <main class="citizen-home__main">
      <div class="citizen-home__map">
        <LocationMap :location="location" :observations="nearby?.observations" :selecting="selecting"
          @ready="mapReady = true" @unavailable="mapFailed = true" @selected="select" @satellite="updateSatellite" />
      </div>
      <section aria-labelledby="location-title" class="citizen-home__panel">
        <h1 id="location-title">{{ tr(homeCopy.locationTitle) }}</h1>
        <p v-if="mapStatus" class="citizen-home__status" role="status">{{ tr(mapStatus) }}</p>
        <div class="citizen-home__actions">
          <button type="button" class="citizen-home__primary" :disabled="locating" @click="locate">
            {{ tr(location?.source === 'geolocation' ? homeCopy.refreshLocation : homeCopy.locationAction) }}
          </button>
          <button v-if="mapFailed && !mapReady" type="button" :aria-expanded="enteringCoordinates"
            @click="enteringCoordinates = !enteringCoordinates">
            {{ tr(enteringCoordinates ? homeCopy.cancel : homeCopy.enterCoordinates) }}
          </button>
          <button v-else type="button" :disabled="!mapReady" @click="toggleSelection">
            {{ tr(selecting ? homeCopy.cancel : homeCopy.chooseMap) }}
          </button>
        </div>
        <ManualCoordinates v-if="enteringCoordinates && mapFailed && !mapReady" @selected="select" />
        <LiveGuidanceAction v-if="location && (nearbyThreat || activeHazard)" :position="location.coordinates"
          :incident-id="activeHazard?.incidentId" />
        <p v-else-if="noThreatNote" class="citizen-home__no-threat" role="status">{{ noThreatNote }}</p>
        <div v-if="activeHazard || nearby || location || issue" class="citizen-home__links">
          <RouterLink v-if="activeHazard" :to="{ name: 'citizen', query: { incident_id: activeHazard.incidentId } }">{{ tr(homeCopy.openIncident) }}</RouterLink>
          <button v-if="location && assessment?.status === 'unavailable'" type="button" @click="assessmentRetry++">{{ tr('Retry assessment') }}</button>
          <button type="button" aria-haspopup="dialog" @click="details?.open()">Details</button>
        </div>
      </section>
    </main>
    <MapDialog ref="details" :title="tr('Location details')">
          <section>
            <h3>{{ tr(status.title) }}</h3>
            <p>{{ tr(assessmentReason ?? status.description) }}</p>
            <p v-if="issue">{{ tr(locationIssues[issue]) }}</p>
            <template v-if="activeHazard">
              <p>{{ tr('First modeled impact') }} · {{ captureTime.format(new Date(activeHazard.firstHazardAt)) }}</p>
            </template>
            <template v-if="nearby">
              <p>{{ tr(observationCopy.total, { count: nearby.count }) }} · Satellite detections checked within {{ nearby.radiusM / 1000 }} km of your point.</p>
              <p v-if="nearby.count > nearby.observations.length">
                {{ tr(observationCopy.listLimit, { shown: nearby.observations.length, count: nearby.count }) }}
              </p>
              <details>
                <summary>{{ tr('Satellite observations') }}</summary>
                <ul>
                  <li v-for="item in nearby.observations" :key="item.id">
                    {{ tr(observationCopy.distance, { distance: observationDistance.format(item.distanceM) }) }} ·
                    <time :datetime="item.observedAt">{{ captureTime.format(new Date(item.observedAt)) }}</time><br />
                    {{ tr(observationCopy.source, { source: item.source }) }} · {{ tr(observationCopy.confidence, { confidence: tr(item.confidence) }) }}
                  </li>
                </ul>
              </details>
              <small>{{ nearby.attribution }}</small>
            </template>
          </section>
          <section v-if="location" :aria-label="tr('Position details')" class="citizen-home__position">
            <strong>{{ tr(location.source === 'geolocation' ? homeCopy.gpsAvailable : homeCopy.manualAvailable) }}</strong>
            <dl>
              <dt>{{ tr(homeCopy.coordinates) }}</dt><dd>{{ location.coordinates[1].toFixed(5) }}°, {{ location.coordinates[0].toFixed(5) }}°</dd>
              <template v-if="location.accuracy !== undefined">
                <dt>{{ tr(homeCopy.accuracy) }}</dt><dd>±{{ Math.round(location.accuracy) }} m</dd>
              </template>
              <dt>{{ tr(homeCopy.selectedAt) }}</dt><dd>{{ captureTime.format(location.timestamp) }}</dd>
            </dl>
            <p v-if="lowAccuracy" role="status">{{ tr(homeCopy.lowAccuracy) }}</p>
          </section>
    </MapDialog>
  </div>
</template>

<style scoped src="./citizenHome.css"></style>
