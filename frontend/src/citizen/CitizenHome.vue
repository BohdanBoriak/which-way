<script setup lang="ts">
import { language, tr } from '../shared/locale'
import LanguageSwitch from '../shared/LanguageSwitch.vue'
import { computed, defineAsyncComponent, defineComponent, h, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { validPosition } from '../api/routeResult'
import type { Position } from '../api/types'
import {
  BrowserLocationError, locationAvailability, preferredMapAccuracy, quickMapPosition, readBrowserLocation,
  type BrowserLocationIssue, type LocationSelection,
} from './browserLocation'
import { assessLocation, type LocationAssessment } from './locationAssessment'
import { assessmentCopy, homeCopy, locationIssues, observationCopy } from './locationCopy'

const notice = (text: string) => defineComponent({ render: () => h('p', { role: 'status' }, tr(text)) })
const LocationMap = defineAsyncComponent({
  loader: () => import('../map/LocationMap.vue'),
  loadingComponent: notice(homeCopy.mapLoading),
  delay: 0,
  errorComponent: notice(homeCopy.mapUnavailable),
})
const location = ref<LocationSelection>()
const locating = ref(false)
const refinement = ref(false)
const issue = ref<BrowserLocationIssue>()
const mapReady = ref(false)
const selecting = ref(false)
const assessment = ref<LocationAssessment | { status: 'checking' }>()
const status = computed(() => assessmentCopy[assessment.value?.status ?? 'waiting'])
const activeIncident = computed(() => assessment.value?.status === 'active_hazard' ? assessment.value.incidentId : '')
const nearby = computed(() => assessment.value?.status === 'nearby_observations' ? assessment.value : undefined)
const unverified = computed(() => assessment.value?.status === 'insufficient_coverage'
  && assessment.value.reason === 'coverage_unverified')
const lowAccuracy = computed(() => (location.value?.accuracy ?? 0) > preferredMapAccuracy)
const locale = computed(() => language.value === 'uk' ? 'uk-UA' : 'en-GB')
const captureTime = computed(() => new Intl.DateTimeFormat(locale.value, {
  dateStyle: 'medium', timeStyle: 'short',
}))
const observationDistance = computed(() => new Intl.NumberFormat(locale.value, {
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
  location.value = { coordinates, source: 'manual', timestamp: Date.now() }
}

watch(location, async (position, _, onCleanup) => {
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
    if (permission.state === 'denied') issue.value = 'permission_denied'
    else void locate()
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
      <strong>WHICH WAY</strong>
      <div class="citizen-home__header-actions">
        <LanguageSwitch />
        <details class="citizen-home__help">
          <summary>{{ tr(homeCopy.help) }}</summary>
          <div><a href="tel:112">{{ tr(homeCopy.call) }}</a></div>
        </details>
      </div>
    </header>
    <main class="citizen-home__main">
      <div class="citizen-home__content">
        <section aria-labelledby="location-title" class="citizen-home__location">
          <h1 id="location-title">{{ tr(homeCopy.locationTitle) }}</h1>
          <p>{{ tr(homeCopy.intro) }}</p>
          <div class="citizen-home__actions">
            <button type="button" class="citizen-home__primary" :disabled="locating" @click="locate">
              {{ tr(location?.source === 'geolocation' ? homeCopy.refreshLocation : homeCopy.locationAction) }}
            </button>
            <button type="button" :disabled="!mapReady" @click="toggleSelection">
              {{ tr(selecting ? homeCopy.cancel : homeCopy.chooseMap) }}
            </button>
          </div>
          <p v-if="selecting" role="status">{{ tr(homeCopy.pickHint) }}</p>
          <p v-if="locating" role="status">{{ tr(refinement ? homeCopy.refining : homeCopy.obtaining) }}</p>
          <p v-else-if="issue" role="status">{{ tr(locationIssues[issue]) }}</p>
          <section class="citizen-home__assessment" aria-live="polite">
            <h2>{{ tr(status.title) }}</h2>
            <p>{{ tr(unverified ? observationCopy.unverified : status.description) }}</p>
            <RouterLink v-if="activeIncident" :to="{ name: 'citizen', query: { incident_id: activeIncident } }">{{ tr(homeCopy.openIncident) }}</RouterLink>
            <template v-if="nearby">
              <p>{{ tr(observationCopy.total, { count: nearby.count }) }}</p>
              <p v-if="nearby.count > nearby.observations.length">
                {{ tr(observationCopy.listLimit, { shown: nearby.observations.length, count: nearby.count }) }}
              </p>
              <details>
                <summary>{{ tr('Satellite observation details') }}</summary>
                <ul class="compact-list">
                  <li v-for="observation in nearby.observations" :key="observation.id">
                    {{ tr(observationCopy.distance, { distance: observationDistance.format(observation.distanceM) }) }} ·
                    <time :datetime="observation.observedAt">{{ captureTime.format(new Date(observation.observedAt)) }}</time><br />
                    {{ tr(observationCopy.source, { source: observation.source }) }} ·
                    {{ tr(observationCopy.confidence, { confidence: tr(observation.confidence) }) }}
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
        </section>
      </div>
      <div class="citizen-home__map">
        <LocationMap :location="location" :selecting="selecting" :observations="nearby?.observations"
          @ready="mapReady = true" @selected="select" />
      </div>
    </main>
    <footer class="citizen-home__footer">
      <span>{{ tr(homeCopy.disclaimer) }}</span>
      <nav>
        <RouterLink :to="{ name: 'demo' }">{{ tr(homeCopy.demo) }}</RouterLink>
        <a href="/operator">{{ tr(homeCopy.operator) }}</a>
      </nav>
    </footer>
  </div>
</template>

<style scoped src="./citizenHome.css"></style>
