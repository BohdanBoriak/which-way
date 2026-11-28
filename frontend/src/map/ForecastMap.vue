<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { LngLatBounds, type GeoJSONSource, type MapLibreMap } from 'maplibre-gl'
import type { Bounds, LineString } from '../api/types'
import { mockMode } from '../shared/mode'
import MapView from './MapView.vue'
import type { ForecastData } from './artifacts'
import { addForecastLayers, forecastSource, initialRouteBearing, mapFeatures } from './layers'

const props = defineProps<{ data?: ForecastData; bounds?: Bounds; offset: number; roadOffset?: number; route?: LineString; label: string; navigation?: boolean; dark?: boolean }>()
const map = shallowRef<MapLibreMap>()
const routeUp = ref(true)
const darkMap = computed(() => props.dark || props.navigation)
const bearing = computed(() => props.navigation ? initialRouteBearing(props.route) : undefined)
const hasHazard = computed(() => props.data?.layers.some((layer) => layer.role === 'hazard_forecast'
  && layer.features.some((feature) => feature.properties.offset_s === props.offset)))

function ready(instance: MapLibreMap) {
  addForecastLayers(instance, darkMap.value)
  map.value = instance
}

watch([map, () => props.data, () => props.bounds, () => props.offset, () => props.roadOffset, () => props.route, bearing], () => {
  map.value?.getSource<GeoJSONSource>(forecastSource)?.setData(
    mapFeatures(props.data, props.offset, props.route, props.bounds, bearing.value, props.roadOffset),
  )
})

const forecastBounds = computed(() => props.data?.manifest.bounds ?? props.bounds)
watch([map, forecastBounds, () => props.route, routeUp], ([instance, bounds, route, follow], previous) => {
  if (!instance) return
  const origin = route?.coordinates[0]
  if (props.navigation && route && origin) {
    const routeBounds = new LngLatBounds(origin, origin)
    for (const position of route.coordinates) {
      routeBounds.extend(position)
      routeBounds.extend([2 * origin[0] - position[0], Math.max(-90, Math.min(90, 2 * origin[1] - position[1]))])
    }
    const heading = follow ? bearing.value ?? 0 : 0
    const rotationChanged = previous[3] !== follow && previous[2] === route
    const camera = instance.cameraForBounds(routeBounds, { bearing: heading, padding: 40, maxZoom: 15 })
    instance.easeTo({ center: origin, bearing: heading, zoom: rotationChanged ? instance.getZoom() : camera?.zoom ?? 13,
      duration: rotationChanged ? 300 : 0 })
  } else if (bounds) {
    instance.fitBounds(bounds, { padding: 32, maxZoom: 14, duration: 0 })
  }
})
</script>

<template>
  <div class="forecast-map" :class="{ 'forecast-map--dark': darkMap }">
    <MapView :label="label" :offline="mockMode" :dark="darkMap" :centered="navigation && Boolean(route)" @ready="ready" />
    <template v-if="navigation && map">
      <button v-if="bearing !== undefined" type="button" class="route-orientation" :aria-pressed="routeUp" @click="routeUp = !routeUp">
        Route up <span v-if="!routeUp" aria-hidden="true">· North up</span>
      </button>
      <ul v-if="route || hasHazard" class="route-map-key" aria-label="Map layers">
        <li v-if="route"><i class="route-swatch" aria-hidden="true" /> Driving route</li>
        <li v-if="hasHazard"><i class="hazard-swatch" aria-hidden="true" /> Forecast hazard</li>
      </ul>
    </template>
    <p v-else-if="bounds && map" class="scenario-extent-key">Scenario area</p>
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
.route-map-key { bottom: .65rem; left: .65rem; display: grid; gap: .3rem; list-style: none; padding: .45rem .75rem; }
.route-map-key li { display: flex; align-items: center; gap: .5rem; }
.route-map-key i { display: inline-block; width: 1.15rem; height: .45rem; border-radius: .15rem; }
.route-swatch { background: #62f5cb; }
.hazard-swatch { background: repeating-linear-gradient(135deg, #ff5148 0 2px, #3d2424 2px 5px); }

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
