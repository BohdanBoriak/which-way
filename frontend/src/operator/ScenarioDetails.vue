<script setup lang="ts">
import type { ScenarioDetail } from '../api/types'
import { formatUtc } from '../shared/time'

defineProps<{ scenario: ScenarioDetail }>()
</script>

<template>
  <p><strong :class="{ 'demo-label': scenario.scenario_type === 'synthetic' }">
    {{ { synthetic: 'Synthetic scenario', historical: 'Historical scenario', current: 'Current scenario' }[scenario.scenario_type] }}
  </strong></p>
  <p>{{ scenario.description }}</p>
  <p>Scenario area (WGS84)<br />
    Longitude {{ scenario.bounds[0] }} to {{ scenario.bounds[2] }}° · Latitude {{ scenario.bounds[1] }} to {{ scenario.bounds[3] }}°
  </p>
  <details open>
    <summary>Configured sources</summary>
    <ul v-if="scenario.data_sources.length" class="compact-list">
      <li v-for="source in scenario.data_sources" :key="source.source_id">
        {{ source.name }} · {{ source.provenance }}<br /><small>{{ source.dataset_reference }}</small>
      </li>
    </ul>
    <p v-else>No configured sources.</p>
  </details>
  <details open>
    <summary>Initial observations</summary>
    <ul v-if="scenario.initial_observations.length" class="compact-list">
      <li v-for="observation in scenario.initial_observations" :key="JSON.stringify([observation.source_id, observation.observation_id])">
        <strong>{{ observation.observation_id }}</strong><br />
        Source {{ scenario.data_sources.find((source) => source.source_id === observation.source_id)?.name ?? observation.source_id }}<br />
        Observed {{ formatUtc(observation.observed_at) }}<br />
        Available {{ formatUtc(observation.received_at) }}
      </li>
    </ul>
    <p v-else>No initial observations available.</p>
  </details>
  <details v-if="scenario.evacuation_points.length">
    <summary>Evacuation points</summary>
    <ul class="compact-list">
      <li v-for="point in scenario.evacuation_points" :key="point.destination_id">
        {{ point.name }} · {{ point.verification_status.replaceAll('_', ' ') }}
      </li>
    </ul>
  </details>
</template>
