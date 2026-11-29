<script setup lang="ts">
import type { ScenarioDetail } from '../api/types'
import type { Manifest } from '../map/artifacts'
import ScenarioProvenance from '../shared/ScenarioProvenance.vue'
import { tr } from '../shared/locale'
import { formatUtc } from '../shared/time'

defineProps<{ scenario: ScenarioDetail; manifest?: Manifest }>()
const status = (value: string) => tr(value.replaceAll('_', ' '))
const degrees = (value: number) => String(Number(value.toFixed(3)))
</script>

<template>
  <ScenarioProvenance :scenario-type="scenario.scenario_type" :sources="manifest?.sources ?? scenario.data_sources"
    :limitations="manifest?.limitations" :model="manifest ? manifest.model : undefined" />
  <details>
    <summary>Scenario details</summary>
    <p>{{ scenario.description }}</p>
    <p>{{ tr('Scenario clock') }} · {{ formatUtc(scenario.reference_time) }}<br />
      <small>{{ tr('Scenario area (WGS84)') }} · {{ degrees(scenario.bounds[0]) }}–{{ degrees(scenario.bounds[2]) }}° E · {{ degrees(scenario.bounds[1]) }}–{{ degrees(scenario.bounds[3]) }}° N</small>
    </p>
  </details>
  <details>
    <summary>{{ tr('Initial observations') }} ({{ scenario.initial_observations.length }})</summary>
    <ul v-if="scenario.initial_observations.length" class="compact-list">
      <li v-for="observation in scenario.initial_observations" :key="JSON.stringify([observation.source_id, observation.observation_id])">
        <strong>{{ observation.observation_id }}</strong><br />
        {{ scenario.data_sources.find((source) => source.source_id === observation.source_id)?.name ?? observation.source_id }}<br />
        {{ tr('observed') }} {{ formatUtc(observation.observed_at) }} · {{ tr('available') }} {{ formatUtc(observation.received_at) }}
      </li>
    </ul>
    <p v-else>{{ tr('No initial observations available.') }}</p>
  </details>
  <details v-if="scenario.demonstration_start_positions.length">
    <summary>{{ tr('Route starting points') }} ({{ scenario.demonstration_start_positions.length }})</summary>
    <ul class="compact-list">
      <li v-for="start in scenario.demonstration_start_positions" :key="start.id">
        {{ start.name }} · {{ start.position.coordinates.join(', ') }}
      </li>
    </ul>
  </details>
  <details v-if="scenario.evacuation_points.length">
    <summary>{{ tr('Evacuation points') }} ({{ scenario.evacuation_points.length }})</summary>
    <ul class="compact-list">
      <li v-for="point in scenario.evacuation_points" :key="point.destination_id">
        {{ point.name }} · <span :class="{ 'verification-label': point.verification_status !== 'officially_verified' }">{{ status(point.verification_status) }}</span>
        <br /><small>{{ point.source }} · {{ tr(point.provenance) }}</small>
      </li>
    </ul>
  </details>
</template>
