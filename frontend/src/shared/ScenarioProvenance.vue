<script setup lang="ts">
import { computed } from 'vue'
import type { ScenarioType, Source } from '../api/types'
import { tr } from './locale'
import { formatUtc } from './time'

const props = defineProps<{
  scenarioType: ScenarioType
  sources: readonly (Source & { observed_at?: string; received_at?: string })[]
  limitations?: readonly string[]
  model?: { name: string; version: string } | null
  compact?: boolean
}>()

const copy = {
  synthetic: {
    badge: 'Synthetic scenario',
    text: 'Synthetic test data. The fire, roads and destinations are invented for practice.',
  },
  historical: {
    badge: 'Historical scenario',
    text: 'Replay of a past wildfire from recorded satellite observations. Forecasts and routes are model estimates.',
  },
  current: {
    badge: 'Current scenario',
    text: 'Live observations. Forecasts and routes are model estimates. Follow official instructions.',
  },
} as const
const entry = computed(() => copy[props.scenarioType])
const link = (value: string) => /^https:\/\//.test(value) ? value : undefined
</script>

<template>
  <div class="provenance" :data-scenario-type="scenarioType">
    <p class="provenance-badge"><strong>{{ tr(entry.badge) }}</strong>
      <span> · {{ tr(scenarioType === 'synthetic' ? 'synthetic data' : 'observed data') }}</span></p>
    <p v-if="!compact">{{ tr(entry.text) }}</p>
    <p v-if="model !== undefined" class="provenance-model">
      {{ tr('Model') }} · <template v-if="model">{{ model.name }} {{ model.version }}</template><template v-else>{{ tr('none (synthetic fixture)') }}</template>
    </p>
    <details v-if="sources.length">
      <summary>Sources ({{ sources.length }})</summary>
      <ul class="provenance-sources">
        <li v-for="source in sources" :key="source.source_id">
          <strong>{{ source.name }}</strong> · {{ tr(source.provenance) }}
          <br /><small>
            <a v-if="link(source.dataset_reference)" :href="link(source.dataset_reference)" target="_blank" rel="noopener">{{ source.dataset_reference }}</a>
            <template v-else>{{ source.dataset_reference }}</template>
            <template v-if="source.observed_at"> · {{ tr('observed') }} {{ formatUtc(source.observed_at) }}</template>
            <template v-if="source.received_at"> · {{ tr('received') }} {{ formatUtc(source.received_at) }}</template>
          </small>
        </li>
      </ul>
    </details>
    <p v-else><small>{{ tr('No configured sources.') }}</small></p>
    <details v-if="limitations?.length" class="provenance-limitations">
      <summary>{{ tr('Limitations ({count})', { count: limitations.length }) }}</summary>
      <ul>
        <li v-for="limitation in limitations" :key="limitation">{{ limitation }}</li>
      </ul>
    </details>
  </div>
</template>

<style scoped>
.provenance { display: grid; gap: .35rem; }
.provenance p { margin: 0; }
.provenance-badge strong {
  display: inline-block;
  padding: .05rem .45rem;
  border: 1px solid currentColor;
  border-radius: .35rem;
  font-size: .9em;
}
.provenance-sources, .provenance-limitations ul { margin: 0; padding-inline-start: 1.1rem; }
.provenance-sources li + li, .provenance-limitations li + li { margin-top: .25rem; }
.provenance-sources small { overflow-wrap: anywhere; }
.provenance-limitations summary { cursor: pointer; }
</style>
