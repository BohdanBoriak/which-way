<script setup lang="ts">
import { tr } from '../shared/locale'
import { computed } from 'vue'
import { formatUtc, atOffset } from '../shared/time'
import { forecastDestinations, type ForecastData } from './artifacts'
import { observationLegend, roadLegend } from './layers'

const props = defineProps<{ data: ForecastData; lockFrame?: boolean; frameLabel?: string; operator?: boolean }>()
const offset = defineModel<number>({ required: true })
const manifest = computed(() => props.data.manifest)
const displayedLayers = computed(() => manifest.value.layers.filter(({ role }) =>
  role !== 'critical_roads' && (props.operator || role !== 'evacuation_deadlines')))
const hazard = computed(() => props.data.layers.find((layer) => layer.role === 'hazard_forecast'))
const destinations = computed(() => forecastDestinations(props.data))
const missingRoles = computed(() =>
  (['observations', 'road_clock', 'evacuation_points'] as const).filter(
    (role) => !props.data.layers.some((layer) => layer.role === role),
  ),
)
const roleNames = {
  observations: 'Observations',
  road_clock: 'Road Clock',
  evacuation_points: 'Evacuation points',
}
</script>

<template>
  <section class="panel" aria-label="Published forecast">
    <h2>{{ tr('Published forecast') }}</h2>
    <p><code>{{ manifest.forecast_id }}</code> · {{ manifest.scenario_type }} · Manifest {{ manifest.schema_version }}</p>
    <dl class="metadata">
      <dt>Reference time</dt><dd>{{ formatUtc(manifest.forecast_reference_time) }}</dd>
      <dt>Created</dt><dd>{{ formatUtc(manifest.created_at) }}</dd>
      <template v-if="operator && manifest.model">
        <dt>Model</dt><dd>{{ manifest.model.name }} {{ manifest.model.version }}</dd>
      </template>
    </dl>
    <p v-if="lockFrame">{{ frameLabel ?? 'Displayed forecast frame at or before departure' }} · {{ formatUtc(atOffset(manifest.forecast_reference_time, offset)) }}</p>
    <label v-else class="field">
      Forecast time · {{ formatUtc(atOffset(manifest.forecast_reference_time, offset)) }}
      <input v-model.number="offset" type="range" min="0" :max="manifest.forecast_horizon_s" :step="manifest.forecast_step_s" />
    </label>
    <p v-if="!hazard?.features.some(({ properties }) => properties.offset_s === offset)" role="status">
      No hazard polygon is published for the selected frame. Route assessment uses the published road model (Road Clock).
    </p>
    <details :open="operator">
      <summary>{{ operator ? 'Layers and data freshness' : 'Map data' }}</summary>
      <ul class="compact-list">
        <li v-for="layer in displayedLayers" :key="layer.id">{{ layer.title }} · {{ layer.provenance.join(', ') }}</li>
        <li v-for="role in missingRoles" :key="role">{{ roleNames[role] }} unavailable</li>
      </ul>
      <ul v-if="operator" class="compact-list">
        <li v-for="source in manifest.sources" :key="source.source_id">
          <strong>{{ source.name }}</strong> · {{ source.provenance }} · {{ source.dataset_reference }}<br />
          Observed {{ formatUtc(source.observed_at) }}<br />
          Received {{ formatUtc(source.received_at) }}
        </li>
      </ul>
      <template v-if="operator">
        <p v-for="limitation in manifest.limitations" :key="limitation">{{ limitation }}</p>
      </template>
    </details>
    <details>
      <summary>{{ tr('Map legend') }}</summary>
      <ul class="compact-list">
        <li v-if="hazard"><i class="legend-swatch" style="background: #ef6944" /> {{ tr('Forecast hazard') }}</li>
        <template v-if="data.layers.some(({ role }) => role === 'observations')">
          <li v-for="entry in observationLegend" :key="entry.label">
            <i class="legend-swatch" :style="{ background: entry.color }" /> {{ entry.label }}
          </li>
        </template>
        <template v-if="data.layers.some(({ role }) => role === 'road_clock')">
          <li v-for="entry in roadLegend" :key="entry.label">
            <i class="legend-swatch" :style="{ background: entry.color }" /> {{ entry.label }}
          </li>
        </template>
        <li v-if="destinations.length"><i class="legend-swatch" style="background: #087c8d" /> {{ tr('Evacuation points') }}</li>
      </ul>
    </details>
    <details v-if="destinations.length">
      <summary>{{ tr('Evacuation points') }}</summary>
      <ul class="compact-list">
        <li v-for="point in destinations" :key="point.destination_id">
          {{ point.name }} · {{ point.verification_status.replaceAll('_', ' ') }}
        </li>
      </ul>
    </details>
  </section>
</template>
