<script setup lang="ts">
import { computed } from 'vue'
import type { ScenarioDetail } from '../api/types'
import { forecastDestinations, type ForecastData } from '../map/artifacts'
import { deadlineLegend, deadlineState } from '../map/deadlines'
import { formatUtc, utcInput } from '../shared/time'
import { deadlineNodeLabels } from './deadlineNodes'
import type { TravelMode } from './routeMode'

const props = defineProps<{ forecast?: ForecastData; time?: string; error: string; travelMode?: TravelMode; scenario?: ScenarioDetail }>()
const emit = defineEmits<{ time: [input: string] }>()
const nodeId = defineModel<string>({ required: true })
const layer = computed(() => props.forecast?.layers.find((layer) => layer.role === 'evacuation_deadlines'))
// Deadlines are computed for driving only. Say so when the operator compares walking routes.
const walking = computed(() => props.travelMode === 'walking')
const title = computed(() => walking.value ? 'Driving deadlines' : 'Evacuation Deadline Map')
const labels = computed(() => {
  const destinations = props.forecast ? forecastDestinations(props.forecast) : []
  const points = destinations.length ? destinations : props.scenario?.evacuation_points ?? []
  const places = [
    ...points.map(({ name, position }) => ({ name, coordinates: position.coordinates })),
    ...(props.scenario?.demonstration_start_positions ?? []).map(({ name, position }) => ({ name, coordinates: position.coordinates })),
  ]
  return deadlineNodeLabels(layer.value?.features ?? [], places)
})
const label = (id: string) => labels.value.get(id) ?? id
// Sorted by label so nodes near the same place sit together in the list.
const options = computed(() => (layer.value?.features ?? []).map(({ properties }) => ({ id: properties.node_id, label: label(properties.node_id) }))
  .sort((a, b) => a.label.localeCompare(b.label, 'en', { numeric: true })))
const selected = computed(() => layer.value?.features.find(({ properties }) => properties.node_id === nodeId.value)?.properties)
</script>

<template>
  <section :aria-label="title">
    <h2>{{ title }}</h2>
    <p v-if="walking" class="deadline-mode" role="note">Driving deadlines only. Walking departure limits are unavailable.</p>
    <p v-if="!layer" role="status">This forecast has no published departure deadlines. The layer is available with Manifest 1.1 preview.</p>
    <template v-else-if="time">
      <p>Model output for planning. Deadlines include the displayed UTC second. Coverage and admissibility depend on the forecast.</p>
      <label class="field">Model time (UTC)
        <input type="datetime-local" step="1" :value="utcInput(time)" @change="emit('time', ($event.target as HTMLInputElement).value)" />
      </label>
      <p v-if="error" class="deadline-error" role="alert">{{ error }}</p>
      <p v-if="!layer.features.length" role="status">No deadline nodes are published for this forecast.</p>
      <template v-else>
        <label class="field">Road network node
          <select v-model="nodeId">
            <option value="">Select a node or tap the map</option>
            <option v-for="option in options" :key="option.id" :value="option.id" :title="option.id">{{ option.label }}</option>
          </select>
        </label>
        <dl v-if="selected" class="metadata">
          <dt>Node</dt><dd :title="selected.node_id">{{ label(selected.node_id) }}<br /><code class="node-id">{{ selected.node_id }}</code></dd>
          <dt>{{ walking ? 'Latest driving departure' : 'Latest departure' }}</dt><dd>{{ selected.latest_departure_time ? formatUtc(selected.latest_departure_time) : 'Unavailable' }}</dd>
          <dt>Status</dt><dd>{{ deadlineLegend[deadlineState(selected, time)].label }}</dd>
          <dt>Provenance</dt><dd>{{ selected.provenance }}</dd>
          <dt>Forecast</dt><dd><code>{{ selected.forecast_id }}</code></dd>
          <dt>Model time</dt><dd>{{ formatUtc(time) }}</dd>
        </dl>
        <ul class="compact-list deadline-legend" aria-label="Deadline statuses">
          <li v-for="item in deadlineLegend" :key="item.label">
            <i class="legend-swatch" aria-hidden="true" :style="{ background: item.color }" /> {{ item.label }}
          </li>
        </ul>
      </template>
    </template>
  </section>
</template>

<style scoped>
h2 { margin: 0; }
p, .metadata, .deadline-legend { margin: .5rem 0; font-size: .875rem; }
.field { margin-block: .5rem; }
.field :is(input, select) { min-height: 44px; color: #eaf0f3; background: #141c20; border-color: #617079; }
.metadata { grid-template-columns: minmax(0, auto) minmax(0, 1fr); overflow-wrap: anywhere; }
.deadline-error { color: #ffb7ac; }
.node-id { font-size: .75rem; opacity: .75; }
.deadline-mode { font-weight: 600; color: #e7b459; }
</style>
