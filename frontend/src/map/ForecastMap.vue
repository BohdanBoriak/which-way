<script setup lang="ts">
import { shallowRef, watch } from 'vue'
import type { GeoJSONSource, MapLibreMap } from 'maplibre-gl'
import type { Bounds, LineString } from '../api/types'
import { mockMode } from '../shared/mode'
import MapView from './MapView.vue'
import type { ForecastData } from './artifacts'
import { addForecastLayers, forecastSource, mapFeatures } from './layers'

const props = defineProps<{ data?: ForecastData; bounds?: Bounds; offset: number; route?: LineString; label: string }>()
const map = shallowRef<MapLibreMap>()
let fittedBounds: Bounds | undefined

function ready(instance: MapLibreMap) {
  addForecastLayers(instance)
  map.value = instance
}

watch([map, () => props.data, () => props.bounds, () => props.offset, () => props.route], () => {
  const instance = map.value
  if (!instance) return
  instance.getSource<GeoJSONSource>(forecastSource)?.setData(mapFeatures(props.data, props.offset, props.route))
  const bounds = props.data?.manifest.bounds ?? props.bounds
  if (bounds && bounds !== fittedBounds) {
    fittedBounds = bounds
    instance.fitBounds(bounds, { padding: 32, maxZoom: 14, duration: 0 })
  }
})
</script>

<template>
  <MapView :label="label" :offline="mockMode" @ready="ready" />
</template>
