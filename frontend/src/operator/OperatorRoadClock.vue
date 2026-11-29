<script setup lang="ts">
import { tr } from '../shared/locale'
import { computed, ref, watch } from 'vue'
import type { ForecastData, RoadProperties } from '../map/artifacts'
import { roadStatus } from '../map/layers'
import { atOffset } from '../shared/time'

const props = defineProps<{ forecast?: ForecastData; offset: number; compact?: boolean }>()
const emit = defineEmits<{ 'update:offset': [offset: number] }>()
const clock = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })
const manifest = computed(() => props.forecast?.manifest)
const roadsPerPage = 10
const page = ref(0)
watch(() => manifest.value?.forecast_id, () => { page.value = 0 })
// Modeled impacts first (earliest arrival first), then segments without data, then segments without modeled impact.
const rank = (road: RoadProperties) => road.seconds_to_hazard !== null ? 0 : road.availability_status === 'unknown' ? 1 : 2
const roads = computed(() => props.forecast?.layers.find((layer) => layer.role === 'road_clock')?.features
  .map((feature) => feature.properties)
  .sort((left, right) => rank(left) - rank(right) || (left.seconds_to_hazard ?? 0) - (right.seconds_to_hazard ?? 0)) ?? [])
const firstRoad = computed(() => page.value * roadsPerPage)
const visibleRoads = computed(() => props.compact
  ? roads.value.slice(0, 4)
  : roads.value.slice(firstRoad.value, firstRoad.value + roadsPerPage))
const ticks = computed(() => {
  if (!manifest.value) return []
  const { forecast_horizon_s: horizon, forecast_step_s: step } = manifest.value
  const interval = Math.ceil(horizon / step / 4) * step
  const offsets = [0]
  for (let value = interval; value < horizon; value += interval) offsets.push(value)
  return [...offsets, horizon]
})
const status = {
  already_affected: 'Affected at the selected time',
  predicted_affected: 'Impact expected',
  not_affected_within_horizon: 'No modeled impact within the horizon',
  unknown: 'Insufficient data',
}
const time = (timestamp: string) => clock.format(new Date(timestamp))
const frameTime = (offset: number) => manifest.value
  ? time(atOffset(manifest.value.forecast_reference_time, offset)) : ''
const percent = (seconds: number) => manifest.value ? 100 * seconds / manifest.value.forecast_horizon_s : 0
const arrival = (road: RoadProperties) => road.hazard_arrival_time ? time(road.hazard_arrival_time) : '—'
// Raw edge ids (osm_28442100_0_forward) are not readable; show a road name or class when the layer carries one,
// otherwise a numbered segment label. The raw id stays available in the row tooltip.
function roadLabel(road: RoadProperties, index: number) {
  const extra = road as RoadProperties & { name?: unknown; road_name?: unknown; road_class?: unknown; highway?: unknown }
  const name = [extra.name, extra.road_name].find((value) => typeof value === 'string' && value.trim())
  if (typeof name === 'string') return name
  const roadClass = [extra.road_class, extra.highway].find((value) => typeof value === 'string' && value.trim())
  const number = (props.compact ? 0 : firstRoad.value) + index + 1
  return typeof roadClass === 'string'
    ? tr('{class} road · segment {number}', { class: tr(roadClass.replaceAll('_', ' ')), number })
    : tr('Road segment {number}', { number })
}
</script>

<template>
  <section class="road-console" :aria-label="compact ? 'Road Clock' : tr('Road Clock timeline')">
    <h2>{{ compact ? 'Road Clock' : tr('Predicted hazard arrival on roads') }}</h2>
    <p v-if="compact" class="road-muted">{{ tr('Model estimates for road segments · UTC') }}</p>
    <p v-if="!manifest" class="road-muted">{{ tr('Time estimates will be available after a forecast is published.') }}</p>
    <template v-else>
      <template v-if="!compact">
        <label class="road-frame">
          <span>{{ tr('Forecast frame') }} <strong>{{ frameTime(offset) }} UTC</strong></span>
          <input type="range" min="0" :max="manifest.forecast_horizon_s" :step="manifest.forecast_step_s"
            :value="offset" @input="emit('update:offset', Number(($event.target as HTMLInputElement).value))">
        </label>
        <div class="road-axis" aria-hidden="true">
          <span v-for="tick in ticks" :key="tick" :style="{ left: percent(tick) + '%' }">{{ frameTime(tick) }}</span>
        </div>
      </template>
      <p v-if="!roads.length" class="road-muted">{{ tr('Road Clock data is unavailable for this forecast.') }}</p>
      <ul v-else class="roads" :class="{ 'roads--timeline': !compact }">
        <li v-for="(road, index) in visibleRoads" :key="road.edge_id" class="road-row" :title="road.edge_id">
          <div class="road-name">
            <strong>{{ roadLabel(road, index) }}</strong>
            <small>{{ tr(status[roadStatus(road, offset)]) }} · {{ road.provenance }}</small>
          </div>
          <div v-if="!compact" class="road-track" :class="'road-track--' + road.availability_status"
            :style="{ '--arrival': percent(road.seconds_to_hazard ?? 0) + '%', '--frame': percent(offset) + '%' }" aria-hidden="true">
            <i class="road-frame-marker" />
            <i v-if="road.seconds_to_hazard !== null" class="road-arrival" />
          </div>
          <strong class="road-time">{{ arrival(road) }}<span v-if="road.hazard_arrival_time" class="sr-road"> UTC</span></strong>
        </li>
      </ul>
      <p v-if="compact && roads.length > visibleRoads.length" class="road-muted">{{ tr('Showing {shown} of {total} segments.', { shown: visibleRoads.length, total: roads.length }) }}</p>
      <nav v-if="!compact && roads.length > roadsPerPage" class="road-pages" :aria-label="tr('Road Clock pages')">
        <button type="button" :disabled="page === 0" @click="page--">{{ tr('Back') }}</button>
        <span role="status">{{ tr('{first}–{last} of {total}', { first: firstRoad + 1, last: firstRoad + visibleRoads.length, total: roads.length }) }}</span>
        <button type="button" :disabled="firstRoad + visibleRoads.length >= roads.length" @click="page++">{{ tr('Next') }}</button>
      </nav>
    </template>
  </section>
</template>

<style scoped>
.road-console { display: grid; gap: .35rem; }
.road-console h2, .road-console p { margin: 0; }
.road-muted, .road-name small { color: #b9c5cc; }
.roads { list-style: none; margin: 0; padding: 0; border: 1px solid #3d484e; border-radius: .75rem; overflow: hidden; }
.road-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: .35rem .65rem; align-items: center; padding: .35rem .7rem; }
.road-row + .road-row { border-top: 1px solid #3d484e; }
.road-name { min-width: 0; overflow-wrap: anywhere; }
.road-name small { display: block; }
.road-time { color: #ffce32; font-variant-numeric: tabular-nums; white-space: nowrap; }
.road-pages { display: flex; justify-content: end; align-items: center; gap: .65rem; font-size: .875rem; }
.road-pages button { min-height: 44px; padding: .25rem .65rem; color: #ffce32; background: #191f23; border: 1px solid #59646b; border-radius: .55rem; cursor: pointer; }
.road-pages button:disabled { opacity: .55; cursor: default; }
.road-frame { display: grid; grid-template-columns: minmax(10rem, auto) 1fr; gap: 1rem; align-items: center; }
.road-frame input { width: 100%; min-width: 0; accent-color: #ffce32; min-height: 44px; }
.road-axis { position: relative; height: 1.4rem; margin-inline: clamp(7rem, 22vw, 16rem) 4.25rem; color: #c2cdd3; font-size: .875rem; }
.road-axis span { position: absolute; transform: translateX(-50%); }
.road-axis span:first-child { transform: none; }
.road-axis span:last-child { transform: translateX(-100%); }
.roads--timeline .road-row { grid-template-columns: clamp(6.25rem, 21vw, 15rem) minmax(0, 1fr) 3.2rem; }
.road-track { position: relative; height: .75rem; border-radius: 999px; background: #398371; }
.road-track--already_affected { background: #cb4543; }
.road-track--predicted_affected { background: linear-gradient(to right, #70efab var(--arrival), #ffca32 var(--arrival), #e62743); }
.road-track--unknown { background: repeating-linear-gradient(135deg, #505d65 0 .3rem, #263037 .3rem .6rem); }
.road-arrival, .road-frame-marker { position: absolute; z-index: 1; transform: translateX(-50%); }
.road-arrival { left: var(--arrival); inset-block: -.15rem; aspect-ratio: 1; border: 2px solid #ffce32; border-radius: 50%; background: #fafafa; }
.road-frame-marker { left: var(--frame); width: 2px; top: -.3rem; bottom: -.3rem; background: #dce7ed; }
.sr-road { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
@media (max-width: 600px) {
  .road-frame { grid-template-columns: 1fr; gap: 0; }
  .road-axis { margin-inline: 0; }
  .roads--timeline .road-row { grid-template-columns: minmax(0, 1fr) auto; }
  .roads--timeline .road-track { grid-area: 2 / 1 / 3 / 3; }
}
</style>
