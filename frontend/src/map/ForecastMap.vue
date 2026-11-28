<script setup lang="ts">
import { tr } from '../shared/locale'
import { computed, ref, shallowRef, watch } from 'vue'
import { LngLatBounds, Marker, type GeoJSONSource, type MapLibreMap } from 'maplibre-gl'
import type { Bounds, Destination, LineString } from '../api/types'
import { mockMode } from '../shared/mode'
import MapView from './MapView.vue'
import type { ForecastData } from './artifacts'
import { addForecastLayers, forecastSource, initialRouteBearing, mapFeatures } from './layers'

const props = withDefaults(defineProps<{
  data?: ForecastData; bounds?: Bounds; offset: number; roadOffset?: number; route?: LineString
  destination?: Destination; label: string; navigation?: boolean; dark?: boolean; active?: boolean
  deadlineTime?: string; deadlineNode?: string
}>(), { active: true })
const emit = defineEmits<{ selectDeadline: [nodeId: string] }>()
const map = shallowRef<MapLibreMap>()
const routeUp = ref(true)
const darkMap = computed(() => props.dark || props.navigation)
const bearing = computed(() => props.navigation ? initialRouteBearing(props.route) : undefined)
const hasHazard = computed(() => props.data?.layers.some((layer) => layer.role === 'hazard_forecast'
  && layer.features.some((feature) => feature.properties.offset_s === props.offset)))
const roadTime = new Intl.DateTimeFormat('uk-UA', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })

function ready(instance: MapLibreMap) {
  addForecastLayers(instance, darkMap.value)
  if (!props.navigation) {
    instance.on('click', 'evacuation-deadlines', ({ features }) => {
      const nodeId = features?.[0]?.properties.node_id
      if (props.deadlineTime && typeof nodeId === 'string') emit('selectDeadline', nodeId)
    })
  }
  map.value = instance
}

watch([map, () => props.data, () => props.bounds, () => props.offset, () => props.roadOffset, () => props.route, bearing,
  () => props.deadlineTime, () => props.deadlineNode], () => {
  map.value?.getSource<GeoJSONSource>(forecastSource)?.setData(
    mapFeatures(props.data, props.offset, props.route, props.bounds, bearing.value, props.roadOffset, props.deadlineTime, props.deadlineNode),
  )
})

const forecastBounds = computed(() => props.data?.manifest.bounds ?? props.bounds)
watch([map, () => props.active, forecastBounds, () => props.route, routeUp], ([instance, active, bounds, route, follow], previous) => {
  if (!instance || !active) return
  if (!previous[1]) instance.resize()
  const origin = route?.coordinates[0]
  if (props.navigation && route && origin) {
    const routeBounds = new LngLatBounds(origin, origin)
    for (const position of route.coordinates) {
      routeBounds.extend(position)
      routeBounds.extend([2 * origin[0] - position[0], Math.max(-90, Math.min(90, 2 * origin[1] - position[1]))])
    }
    const heading = follow ? bearing.value ?? 0 : 0
    const rotationChanged = previous[4] !== follow && previous[3] === route
    const camera = instance.cameraForBounds(routeBounds, { bearing: heading, padding: 40, maxZoom: 15 })
    instance.easeTo({ center: origin, bearing: heading, zoom: rotationChanged ? instance.getZoom() : camera?.zoom ?? 13,
      duration: rotationChanged ? 300 : 0 })
  } else if (bounds) {
    instance.fitBounds(bounds, { padding: 32, maxZoom: 14, duration: 0 })
  }
}, { flush: 'post' })

watch([map, () => props.data, () => props.destination], ([instance, data, destination], _, onCleanup) => {
  if (!instance) return
  const markers: Marker[] = []
  onCleanup(() => markers.forEach((marker) => marker.remove()))
  if (props.navigation && destination) {
    const tag = document.createElement('span')
    tag.className = 'map-destination-tag'
    tag.textContent = destination.name
    markers.push(new Marker({ element: tag, anchor: 'bottom-left', offset: [4, -4] })
      .setLngLat(destination.position.coordinates).addTo(instance))
  }
  if (!props.dark || props.navigation) return
  const roads = data?.layers.find((layer) => layer.role === 'road_clock')?.features
    .filter(({ properties }) => properties.hazard_arrival_time !== null)
    .sort((a, b) => (a.properties.seconds_to_hazard ?? 0) - (b.properties.seconds_to_hazard ?? 0))
  for (const road of roads?.slice(0, 2) ?? []) {
    const timestamp = road.properties.hazard_arrival_time
    const middle = Math.floor(road.geometry.coordinates.length / 2)
    const [lng, lat] = road.geometry.coordinates[middle]
    const [prevLng, prevLat] = road.geometry.coordinates[middle - 1]
    if (!timestamp) continue
    const tag = document.createElement('span')
    tag.className = 'map-road-time'
    tag.title = road.properties.edge_id
    tag.textContent = roadTime.format(new Date(timestamp)) + ' UTC'
    markers.push(new Marker({ element: tag, anchor: 'bottom', offset: [0, -6] })
      .setLngLat([(lng + prevLng) / 2, (lat + prevLat) / 2]).addTo(instance))
  }
})
</script>

<template>
  <div class="forecast-map" :class="{ 'forecast-map--dark': darkMap }">
    <MapView :label="label" :offline="mockMode" :dark="darkMap" :centered="navigation && Boolean(route)" @ready="ready" />
    <template v-if="map && darkMap">
      <button v-if="navigation && bearing !== undefined" type="button" class="route-orientation"
        :aria-label="tr('Orient to the initial route segment')" :aria-pressed="routeUp" @click="routeUp = !routeUp">
        {{ tr(routeUp ? 'Route start up' : 'North up') }}
      </button>
      <span v-if="navigation && bearing !== undefined" class="map-origin-tag">{{ tr('Start') }}</span>
      <ul v-if="route || hasHazard" class="route-map-key" :aria-label="tr('Map layers')">
        <li v-if="route"><i class="route-swatch" aria-hidden="true" /> {{ tr('Driving route') }}</li>
        <li v-if="hasHazard"><i class="hazard-swatch" aria-hidden="true" /> {{ tr('Forecast hazard') }}</li>
      </ul>
    </template>
    <p v-if="bounds && map && !hasHazard && !route" class="scenario-extent-key">{{ tr('Scenario area') }}</p>
  </div>
</template>

<style scoped>
.forecast-map--dark { position: relative; }
.forecast-map--dark .scenario-extent-key { background: #142027; color: #eef4f5; border: 1px solid #40525a; border-radius: .5rem; }
.route-orientation, .route-map-key {
  position: absolute;
  margin: 0;
  background: #142027;
  color: #eef4f5;
  border: 1px solid #40525a;
  border-radius: .65rem;
  font-size: .875rem;
}
.route-orientation { top: .65rem; left: .65rem; min-height: 44px; padding: .45rem .75rem; cursor: pointer; }
.route-orientation[aria-pressed='true'] { border-color: #62f5cb; }
.route-map-key { bottom: .45rem; left: .55rem; display: flex; flex-wrap: wrap; gap: .2rem .65rem; list-style: none; padding: .25rem .5rem; font-size: .75rem; }
.route-map-key li { display: flex; align-items: center; gap: .5rem; }
.route-map-key i { display: inline-block; width: 1.15rem; height: .45rem; border-radius: .15rem; }
.route-swatch { background: #62f5cb; }
.hazard-swatch { background: repeating-linear-gradient(135deg, #ff5148 0 2px, #3d2424 2px 5px); }
.map-origin-tag, :deep(.map-road-time), :deep(.map-destination-tag) {
  border: 1px solid #9aabad;
  border-radius: .35rem;
  background: #141b1df2;
  color: #f4f7f7;
  padding: .15rem .4rem;
  font-size: .75rem;
  font-weight: 700;
  line-height: 1.25;
}
.map-origin-tag { position: absolute; top: calc(50% - 2.3rem); left: 50%; transform: translateX(-50%); pointer-events: none; }
:deep(.map-road-time) { border-color: #ffc924; color: #ffc924; font-variant-numeric: tabular-nums; }
:deep(.map-destination-tag) { max-width: min(42vw, 13rem); border-color: #62f5cb; color: #aeffe2; overflow-wrap: anywhere; }
:deep(.map-destination-tag::before) { content: '⚑'; margin-inline-end: .25rem; }

.scenario-extent-key {
  position: absolute;
  top: var(--space-3);
  left: var(--space-3);
  margin: 0;
  padding: var(--space-1) var(--space-2);
  background: var(--color-surface);
  font-size: var(--font-size-sm);
}

.scenario-extent-key::before {
  content: '';
  display: inline-block;
  width: 1.25rem;
  margin-right: var(--space-2);
  vertical-align: middle;
  border-top: 2px dashed var(--color-accent);
}
</style>
