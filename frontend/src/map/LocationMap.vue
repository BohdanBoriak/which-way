<script setup lang="ts">
import { tr } from '../shared/locale'
import { shallowRef, watch } from 'vue'
import type { FeatureCollection, Point } from 'geojson'
import { LngLatBounds, type GeoJSONSource, type MapLibreMap } from 'maplibre-gl'
import type { Position } from '../api/types'
import type { LocationSelection } from '../citizen/browserLocation'
import type { ThermalObservation } from '../citizen/locationAssessment'
import { homeCopy } from '../citizen/locationCopy'
import { locationGeometry } from './locationGeometry'
import MapView from './MapView.vue'

const props = defineProps<{ location?: LocationSelection; selecting: boolean; observations?: readonly ThermalObservation[] }>()
const emit = defineEmits<{ ready: []; selected: [coordinates: Position] }>()
const map = shallowRef<MapLibreMap>()
const source = 'citizen-position'
const thermalSource = 'satellite-thermal-anomalies'

function thermalGeometry(observations: readonly ThermalObservation[] = []): FeatureCollection<Point> {
  return {
    type: 'FeatureCollection',
    features: observations.map(({ id, coordinates }) => ({
      type: 'Feature', id, geometry: { type: 'Point', coordinates }, properties: {},
    })),
  }
}

function ready(instance: MapLibreMap) {
  instance.addSource(source, { type: 'geojson', data: locationGeometry() })
  instance.addLayer({
    id: 'citizen-accuracy', type: 'fill', source, filter: ['==', ['geometry-type'], 'Polygon'],
    paint: { 'fill-color': '#40b6ff', 'fill-opacity': .2, 'fill-outline-color': '#6cd4ff' },
  })
  instance.addSource(thermalSource, { type: 'geojson', data: thermalGeometry(props.observations) })
  instance.addLayer({
    id: thermalSource, type: 'circle', source: thermalSource,
    paint: { 'circle-color': '#ffbd59', 'circle-radius': 6, 'circle-stroke-color': '#351f07', 'circle-stroke-width': 2 },
  })
  instance.addLayer({
    id: 'citizen-position', type: 'circle', source, filter: ['==', ['geometry-type'], 'Point'],
    paint: { 'circle-color': '#237ff1', 'circle-radius': 8, 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 3 },
  })
  instance.on('click', ({ lngLat }) => {
    if (props.selecting) emit('selected', [lngLat.wrap().lng, lngLat.lat])
  })
  map.value = instance
  emit('ready')
}

function selectCenter() {
  const center = map.value?.getCenter().wrap()
  if (center) emit('selected', [center.lng, center.lat])
}

function showObservations() {
  if (!map.value || !props.location || !props.observations?.length) return
  const { coordinates } = props.location
  const bounds = new LngLatBounds(coordinates, coordinates)
  for (const observation of props.observations) bounds.extend(observation.coordinates)
  map.value.fitBounds(bounds, { maxZoom: 16, padding: 40, duration: 0 })
}

watch(() => props.observations, (observations) => {
  map.value?.getSource<GeoJSONSource>(thermalSource)?.setData(thermalGeometry(observations))
})

watch([map, () => props.location], ([instance, location]) => {
  if (!instance) return
  const data = locationGeometry(location)
  instance.getSource<GeoJSONSource>(source)?.setData(data)
  if (!location) return
  const { coordinates, source: method } = location
  const area = data.features.find(({ geometry }) => geometry.type === 'Polygon')?.geometry
  if (area?.type === 'Polygon') {
    const bounds = new LngLatBounds(coordinates, coordinates)
    for (const point of area.coordinates[0] ?? []) bounds.extend([point[0]!, point[1]!])
    instance.fitBounds(bounds, { maxZoom: 16, padding: 40, duration: 0 })
  } else {
    instance.jumpTo({ center: coordinates, zoom: method === 'geolocation' ? 16 : instance.getZoom() })
  }
})
</script>

<template>
  <div class="location-map" :class="{ 'location-map--selecting': selecting }">
    <MapView :label="tr(homeCopy.mapLabel)" dark @ready="ready" />
    <button v-if="selecting && map" type="button" class="location-map__control" @click="selectCenter">{{ tr(homeCopy.chooseCenter) }}</button>
    <button v-else-if="map && observations?.length" type="button" class="location-map__control" @click="showObservations">
      <span class="location-map__thermal-marker" aria-hidden="true"></span>
      {{ tr('Show satellite thermal anomalies on the map') }}
    </button>
  </div>
</template>

<style scoped>
.location-map { position: relative; height: 100%; }
.location-map :deep(.map-view) { min-height: 0; }
.location-map--selecting :deep(.maplibregl-canvas-container) { cursor: crosshair; }
.location-map__control {
  position: absolute;
  top: .75rem;
  left: .75rem;
  min-height: 44px;
  padding: .45rem .75rem;
  color: #f3f7f7;
  background: #142027;
  border: 1px solid #57727e;
  border-radius: .65rem;
}
.location-map__thermal-marker {
  display: inline-block;
  width: .65rem;
  height: .65rem;
  margin-inline-end: .3rem;
  border-radius: 50%;
  background: #ffbd59;
}
</style>
