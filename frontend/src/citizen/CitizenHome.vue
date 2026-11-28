<script setup lang="ts">
import { computed, defineAsyncComponent, defineComponent, h, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { validPosition } from '../api/routeResult'
import type { Position } from '../api/types'
import {
  BrowserLocationError, locationAvailability, readBrowserLocation, type BrowserLocationIssue, type LocationSelection,
} from './browserLocation'
import { assessLocation, type LocationAssessment } from './locationAssessment'
import { assessmentCopy, homeCopy, locationIssues } from './locationCopy'

const notice = (text: string) => defineComponent({ render: () => h('p', { role: 'status' }, text) })
const LocationMap = defineAsyncComponent({
  loader: () => import('../map/LocationMap.vue'),
  loadingComponent: notice(homeCopy.mapLoading),
  delay: 0,
  errorComponent: notice(homeCopy.mapUnavailable),
})
const location = ref<LocationSelection>()
const locating = ref(false)
const issue = ref<BrowserLocationIssue>()
const mapReady = ref(false)
const selecting = ref(false)
const assessment = ref<LocationAssessment | { status: 'checking' }>({ status: 'unavailable' })
const status = computed(() => assessmentCopy[assessment.value.status])
const activeIncident = computed(() => assessment.value.status === 'active_hazard'
  && /^[A-Za-z0-9_-]+$/.test(assessment.value.incidentId) ? assessment.value.incidentId : '')
const lowAccuracy = computed(() => (location.value?.accuracy ?? 0) > 100)
const captureTime = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium', timeStyle: 'short' })
let request = 0
let mounted = true

async function locate() {
  const current = ++request
  locating.value = true
  selecting.value = false
  issue.value = undefined
  try {
    const latest = await readBrowserLocation()
    if (current === request) location.value = latest
  } catch (error) {
    if (current === request) issue.value = error instanceof BrowserLocationError ? error.issue : 'position_unavailable'
  } finally {
    if (current === request) locating.value = false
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
  if (!position) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  assessment.value = { status: 'checking' }
  try {
    const result = await assessLocation(position, controller.signal)
    if (!controller.signal.aborted) assessment.value = result
  } catch {
    if (!controller.signal.aborted) assessment.value = { status: 'unavailable' }
  }
})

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
      <details class="citizen-home__help">
        <summary>{{ homeCopy.help }}</summary>
        <div><a href="tel:112">{{ homeCopy.call }}</a></div>
      </details>
    </header>
    <main class="citizen-home__main">
      <div class="citizen-home__content">
        <section aria-labelledby="location-title" class="citizen-home__location">
          <h1 id="location-title">{{ homeCopy.locationTitle }}</h1>
          <p>{{ homeCopy.intro }}</p>
          <div class="citizen-home__actions">
            <button type="button" class="citizen-home__primary" :disabled="locating" @click="locate">
              {{ location?.source === 'geolocation' ? homeCopy.refreshLocation : homeCopy.locationAction }}
            </button>
            <button type="button" :disabled="!mapReady" @click="selecting = !selecting">
              {{ selecting ? homeCopy.cancel : homeCopy.chooseMap }}
            </button>
          </div>
          <p v-if="selecting" role="status">{{ homeCopy.pickHint }}</p>
          <p v-if="locating" role="status">{{ homeCopy.obtaining }}</p>
          <p v-else-if="issue" role="status">{{ locationIssues[issue] }}</p>
          <section v-if="location" aria-label="Position details" class="citizen-home__position">
            <strong>{{ location.source === 'geolocation' ? homeCopy.gpsAvailable : homeCopy.manualAvailable }}</strong>
            <dl>
              <dt>{{ homeCopy.coordinates }}</dt><dd>{{ location.coordinates[1].toFixed(5) }}°, {{ location.coordinates[0].toFixed(5) }}°</dd>
              <template v-if="location.accuracy !== undefined">
                <dt>{{ homeCopy.accuracy }}</dt><dd>±{{ Math.round(location.accuracy) }} m</dd>
              </template>
              <dt>{{ homeCopy.selectedAt }}</dt><dd>{{ captureTime.format(location.timestamp) }}</dd>
            </dl>
            <p v-if="lowAccuracy" role="status">{{ homeCopy.lowAccuracy }}</p>
          </section>
        </section>
        <section class="citizen-home__assessment" aria-live="polite">
          <h2>{{ status.title }}</h2>
          <p>{{ status.description }}</p>
          <RouterLink v-if="activeIncident" :to="{ name: 'citizen', query: { incident_id: activeIncident } }">{{ homeCopy.openIncident }}</RouterLink>
        </section>
      </div>
      <div class="citizen-home__map">
        <LocationMap :location="location" :selecting="selecting" @ready="mapReady = true" @selected="select" />
      </div>
    </main>
    <footer class="citizen-home__footer">
      <span>{{ homeCopy.disclaimer }}</span>
      <nav>
        <RouterLink :to="{ name: 'demo' }">{{ homeCopy.demo }}</RouterLink>
        <a href="/operator">{{ homeCopy.operator }}</a>
      </nav>
    </footer>
  </div>
</template>

<style scoped src="./citizenHome.css"></style>
