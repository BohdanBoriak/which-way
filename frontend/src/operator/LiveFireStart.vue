<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { describeError } from '../api/client'
import type { Bbox } from '../api/liveFires'
import { createLiveScenario, groupHotspots, type HotspotGroup } from '../api/liveScenario'
import { api } from '../api/operations'
import type { Bounds, ScenarioDetail } from '../api/types'
import { language } from '../shared/locale'
import { formatUtc } from '../shared/time'

const props = defineProps<{ bounds?: Bounds; disabled?: boolean }>()
const emit = defineEmits<{ created: [scenario: ScenarioDetail] }>()

// Local strings keep this component independent of the shared dictionary.
const uk = new Map<string, string>([
  ['Start from a live satellite detection', 'Почати з актуального супутникового виявлення'],
  ['Current event · live data', 'Поточна подія · актуальні дані'],
  ['Search area', 'Район пошуку'],
  ['Around the selected scenario', 'Навколо вибраного сценарію'],
  ['Find detections', 'Знайти виявлення'],
  ['Build forecast area', 'Побудувати район прогнозу'],
  ['Building… roads, places and wind are downloaded (up to a minute).', 'Побудова… завантажуються дороги, населені пункти й вітер (до хвилини).'],
  ['No nominal or high confidence detections in this area in the last 24 h.', 'За останні 24 год у цьому районі немає виявлень із нормальною чи високою достовірністю.'],
  ['detections', 'виявлень'],
  ['latest', 'останнє'],
  ['Assumptions', 'Припущення'],
])
const t = (text: string) => (language.value === 'uk' ? uk.get(text) ?? text : text)
const assumptions = [
  'NASA FIRMS VIIRS hotspots (375 m pixels) seed the fire; a hotspot is not a perimeter and may be a non-wildfire heat source.',
  'Spread rates are the literature assumption of the EMSR435 replay, not calibrated for this fire.',
  'One Open-Meteo current 10 m wind value applies to the whole area and horizon.',
  'Roads and destinations are OpenStreetMap data; destinations are real places not verified as safe or open.',
  'Start positions are demonstration road nodes near the detection.',
]

const regions: Record<string, Bbox> = {
  Ukraine: [22, 44, 41, 53],
  Europe: [-10, 35, 20, 60],
  'Eastern Europe': [20, 40, 50, 60],
}
const region = ref(props.bounds ? 'scenario' : 'Ukraine')
const groups = ref<HotspotGroup[]>()
const loading = ref(false)
const creating = ref<string>()
const error = ref('')
let controller: AbortController | undefined
onBeforeUnmount(() => controller?.abort())

function searchBox(): Bbox {
  if (region.value !== 'scenario' || !props.bounds) return regions[region.value] ?? regions.Ukraine
  const [west, south, east, north] = props.bounds
  const clamp = (value: number, limit: number) => Math.max(-limit, Math.min(limit, value))
  return [clamp(west - 1.5, 180), clamp(south - 1, 90), clamp(east + 1.5, 180), clamp(north + 1, 90)]
}

async function search() {
  controller?.abort()
  const current = controller = new AbortController()
  loading.value = true
  error.value = ''
  try {
    const layer = await api.liveFires(searchBox(), current.signal)
    if (current.signal.aborted) return
    if (layer.status !== 'available') throw new Error(layer.reason ?? 'unavailable')
    groups.value = groupHotspots(layer.hotspots)
  } catch (failure) {
    if (!current.signal.aborted) error.value = describeError(failure)
  } finally {
    if (controller === current) loading.value = false
  }
}

async function build(group: HotspotGroup) {
  const key = group.position.join(',')
  creating.value = key
  error.value = ''
  try {
    emit('created', await createLiveScenario(group.position))
  } catch (failure) {
    error.value = describeError(failure)
  } finally {
    creating.value = undefined
  }
}
</script>

<template>
  <section class="panel live-start" aria-labelledby="live-start-heading">
    <h2 id="live-start-heading">{{ t('Start from a live satellite detection') }}</h2>
    <p class="live-start__mode">{{ t('Current event · live data') }}</p>
    <div class="live-start__search">
      <label class="field">{{ t('Search area') }}
        <select v-model="region" :disabled="loading">
          <option v-if="bounds" value="scenario">{{ t('Around the selected scenario') }}</option>
          <option v-for="name in Object.keys(regions)" :key="name" :value="name">{{ name }}</option>
        </select>
      </label>
      <button type="button" class="secondary" :disabled="loading || disabled || Boolean(creating)" @click="search">{{ t('Find detections') }}</button>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="creating" role="status">{{ t('Building… roads, places and wind are downloaded (up to a minute).') }}</p>
    <p v-if="groups && !groups.length" role="status">{{ t('No nominal or high confidence detections in this area in the last 24 h.') }}</p>
    <ul v-if="groups?.length" class="compact-list">
      <li v-for="group in groups" :key="group.position.join(',')">
        <strong>{{ group.position[1].toFixed(3) }}° N, {{ group.position[0].toFixed(3) }}° E</strong>
        · {{ group.count }} {{ t('detections') }} · {{ t('latest') }} {{ formatUtc(group.latest) }}
        <template v-if="group.maxFrpMw !== null"> · FRP ≤ {{ group.maxFrpMw.toFixed(0) }} MW</template>
        <br />
        <button type="button" :disabled="disabled || Boolean(creating)" @click="build(group)">{{ t('Build forecast area') }}</button>
      </li>
    </ul>
    <details>
      <summary>{{ t('Assumptions') }}</summary>
      <ul class="compact-list">
        <li v-for="item in assumptions" :key="item">{{ item }}</li>
      </ul>
    </details>
  </section>
</template>

<style scoped>
.live-start__mode { margin: 0 0 .5rem; font-size: .85rem; opacity: .8; }
.live-start__search { display: flex; gap: .5rem; align-items: end; flex-wrap: wrap; }
.live-start li + li { margin-top: .5rem; }
</style>
