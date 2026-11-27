<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import ForecastDetails from '../map/ForecastDetails.vue'
import ForecastMap from '../map/ForecastMap.vue'
import ModeStatus from '../shared/ModeStatus.vue'
import PrototypeNotice from '../shared/PrototypeNotice.vue'
import StatusMessage from '../shared/StatusMessage.vue'
import { mockMode } from '../shared/mode'
import { formatUtc } from '../shared/time'
import { useCitizen } from './useCitizen'

const navigation = useRoute()
const incidentId = computed(() => {
  const id = navigation.query.incident_id
  return typeof id === 'string' && /^[A-Za-z0-9_-]+$/.test(id) ? id : ''
})
const linkError = computed(() => {
  if (incidentId.value) return ''
  return navigation.query.incident_id === undefined
    ? 'This link is missing an incident ID. Open the Citizen Interface from the Operator Dashboard.'
    : 'This link has an invalid incident ID. Open a current link from the Operator Dashboard.'
})
const {
  incident, scenario, forecast, offset, origins, start, departure, destination, destinations,
  location, locating, locationError, canLocate, point, route, loading, routing, loadError, routeError,
  refresh, calculate, locate,
} = useCitizen(incidentId)
const geometry = computed(() => route.value?.status === 'route_found' ? route.value.geometry : undefined)
</script>

<template>
  <header class="app-header">
    <h1>WHICH WAY · Citizen Interface</h1>
    <ModeStatus @retry="refresh" />
  </header>
  <PrototypeNotice />
  <main class="workbench citizen-workbench">
    <ForecastMap class="workbench-map" label="Evacuation map" :data="forecast" :bounds="scenario?.bounds" :offset="offset" :route="geometry" />
    <div class="workbench-controls">
      <section class="panel">
        <h2>Evacuation route</h2>
        <template v-if="incident">
          <p>Incident <code>{{ incident.incident_id }}</code> · {{ incident.status }}</p>
          <p v-if="scenario">{{ scenario.name }}<br />
            <strong v-if="scenario.scenario_type === 'synthetic'" class="demo-label">Synthetic scenario</strong>
          </p>
        </template>
        <StatusMessage :loading="loading && !forecast" :error="linkError || loadError"
          :empty="incident?.forecast_id === null ? 'No forecast has been published yet.' : ''" />
        <template v-if="scenario && !forecast">
          <h3>Demonstration starting positions</h3>
          <ul v-if="origins.length" class="compact-list">
            <li v-for="origin in origins" :key="origin.id">
              {{ origin.name }} · {{ origin.provenance }}<br />
              <small>Longitude {{ origin.position.coordinates[0] }}°, latitude {{ origin.position.coordinates[1] }}°</small>
            </li>
          </ul>
          <p v-else>No demonstration starting positions available.</p>
        </template>
        <button v-if="incidentId" type="button" class="secondary" :disabled="loading" @click="refresh">
          {{ loadError ? 'Retry incident' : 'Refresh incident' }}
        </button>
        <form v-if="forecast" class="form-stack" @submit.prevent="calculate">
          <label class="field">Starting position
            <select v-model="start" required>
              <option value="" disabled>Select a starting position</option>
              <option v-for="origin in origins" :key="origin.id" :value="origin.id">{{ origin.name }} · synthetic</option>
              <option v-if="location" value="location">My location</option>
            </select>
          </label>
          <template v-if="canLocate">
            <button class="secondary" type="button" :disabled="locating" @click="locate">
              {{ locating ? 'Finding location…' : 'Use my location' }}
            </button>
            <small>Your location is sent only when you request a route.</small>
          </template>
          <small v-else-if="!mockMode">Location access requires a supported browser in a secure context.</small>
          <StatusMessage :error="locationError" />
          <label class="field">Departure time (UTC)
            <input v-model="departure" type="datetime-local" step="1" required />
          </label>
          <small v-if="mockMode">Test departures (UTC) · 12:05 route found · 12:15 no route · 12:35 insufficient data.</small>
          <label class="field">Evacuation point
            <select v-model="destination">
              <option value="">Let the backend choose</option>
              <option v-for="item in destinations" :key="item.destination_id" :value="item.destination_id">
                {{ item.name }} · {{ item.verification_status.replaceAll('_', ' ') }}
              </option>
            </select>
          </label>
          <button type="submit" :disabled="routing || !point">Find driving route</button>
        </form>
        <StatusMessage :loading="routing" :error="routeError" />
        <div v-if="route" class="route-result" role="status">
          <template v-if="route.status === 'route_found'">
            <h3>Modeled driving route</h3>
            <dl class="metadata">
              <dt>Destination</dt><dd>{{ route.destination.name }} · {{ route.destination.verification_status.replaceAll('_', ' ') }}</dd>
              <dt>Distance</dt><dd>{{ (route.distance_m / 1000).toLocaleString() }} km</dd>
              <dt>Duration</dt><dd>{{ Math.floor(route.duration_s / 60) }} min {{ route.duration_s % 60 }} s</dd>
              <dt>Estimated arrival</dt><dd>{{ formatUtc(route.estimated_arrival_time) }}</dd>
              <template v-if="route.minimum_time_margin_s !== undefined">
                <dt>Modeled time margin</dt><dd>{{ route.minimum_time_margin_s }} s</dd>
              </template>
            </dl>
          </template>
          <template v-else>
            <h3>{{ route.status === 'no_route' ? 'No admissible route' : 'Insufficient data' }}</h3>
            <p>{{ route.reason }}</p>
          </template>
          <ul v-if="route.warnings.length" class="compact-list">
            <li v-for="warning in route.warnings" :key="warning">{{ warning }}</li>
          </ul>
        </div>
      </section>
      <ForecastDetails v-if="forecast" v-model="offset" :data="forecast" />
    </div>
  </main>
</template>
