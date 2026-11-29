<script setup lang="ts">
import { tr } from '../shared/locale'
import { computed, nextTick, ref, shallowRef, useTemplateRef, watch } from 'vue'
import { LngLatBounds, Marker, type GeoJSONSource, type MapLibreMap } from 'maplibre-gl'
import type { Bounds, Destination, LineString, Position, RouteRiskLevel, TravelMode } from '../api/types'
import { atOffset } from '../shared/time'
import { mockMode } from '../shared/mode'
import MapView from './MapView.vue'
import type { ForecastData } from './artifacts'
import { addForecastLayers, forecastSource, initialRouteBearing, mapFeatures, roadLegend, routeColor } from './layers'
import { deadlineLegend } from './deadlines'

const props = withDefaults(defineProps<{
  data?: ForecastData; bounds?: Bounds; offset: number; roadOffset?: number; route?: LineString
  destination?: Destination; label: string; navigation?: boolean; dark?: boolean; active?: boolean
  deadlineTime?: string; deadlineNode?: string
  visibility?: boolean; selecting?: boolean; access?: LineString
  routeRisk?: RouteRiskLevel; destinationAtRisk?: boolean; blockers?: readonly string[]
  travelMode?: TravelMode; alternative?: LineString
}>(), { active: true, travelMode: 'driving' })
const emit = defineEmits<{ selectDeadline: [nodeId: string]; ready: []; selectPosition: [position: Position]; frame: [offset: number] }>()
const map = shallowRef<MapLibreMap>()
const mapSize = ref('')
const routeUp = ref(false)
const visibilityOpen = ref(mockMode && Boolean(props.visibility))
const visibilityTrigger = useTemplateRef('visibility-trigger')
const visibilityPanel = useTemplateRef('visibility-panel')
const tilted = ref(false)
const showHazard = ref(true)
const showRoads = ref(true)
const showRoute = ref(true)
const showDestinations = ref(true)
const showObservations = ref(true)
const speed = ref(1)
const playing = ref(false)
const darkMap = computed(() => props.dark || props.navigation)
const bearing = computed(() => initialRouteBearing(props.route))
const hazardLayer = computed(() => props.data?.layers.find((layer) => layer.role === 'hazard_forecast'))
const hasHazard = computed(() => hazardLayer.value?.features.some((feature) => feature.properties.offset_s === props.offset))
const currentHazards = computed(() => hazardLayer.value?.features.filter(({ properties }) => properties.offset_s === props.offset) ?? [])
const roadTime = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })
const hasRoads = computed(() => props.data?.layers.some((layer) => layer.role === 'road_clock' && layer.features.length))
const hasDestinations = computed(() => props.data?.layers.some((layer) => layer.role === 'evacuation_points' && layer.features.length))
const hasObservations = computed(() => props.data?.layers.some((layer) => layer.role === 'observations' && layer.features.length))
const manifest = computed(() => props.data?.manifest)
const walking = computed(() => props.travelMode === 'walking')
const routeName = computed(() => walking.value ? 'Walking route' : 'Driving route')
// The deadlines layer is computed for driving only, so name it explicitly next to a walking route.
const deadlinesName = computed(() => walking.value ? 'Driving deadlines' : 'Evacuation deadlines')
const frameTime = computed(() => manifest.value
  ? roadTime.format(new Date(atOffset(manifest.value.forecast_reference_time, props.offset))) : '')

watch([visibilityOpen, playing, speed, manifest], ([open, running, rate, forecast], _, onCleanup) => {
  if (!open || !running || !forecast) return
  const timer = window.setInterval(() => {
    const next = props.offset + forecast.forecast_step_s
    emit('frame', Math.min(next, forecast.forecast_horizon_s))
    if (next >= forecast.forecast_horizon_s) playing.value = false
  }, 1000 / rate)
  onCleanup(() => window.clearInterval(timer))
})
watch([visibilityOpen, manifest], () => { playing.value = false })

function togglePlayback() {
  if (!manifest.value) return
  if (!playing.value && props.offset >= manifest.value.forecast_horizon_s) emit('frame', 0)
  playing.value = !playing.value
}

async function closeVisibility() {
  visibilityOpen.value = false
  await nextTick()
  visibilityTrigger.value?.focus()
}

function selectCenter() {
  const center = map.value?.getCenter().wrap()
  if (center) emit('selectPosition', [center.lng, center.lat])
}

function ready(instance: MapLibreMap) {
  addForecastLayers(instance, darkMap.value, !props.navigation && Boolean(props.dark))
  if (!props.navigation) {
    instance.on('click', 'evacuation-deadlines', ({ features }) => {
      const nodeId = features?.[0]?.properties.node_id
      if (props.deadlineTime && typeof nodeId === 'string') emit('selectDeadline', nodeId)
    })
  }
  instance.on('click', ({ lngLat }) => {
    if (props.selecting) emit('selectPosition', [lngLat.wrap().lng, lngLat.lat])
  })
  const updateSize = () => {
    const { clientWidth, clientHeight } = instance.getContainer()
    mapSize.value = `${clientWidth}x${clientHeight}`
  }
  instance.on('resize', updateSize)
  updateSize()
  map.value = instance
  emit('ready')
}

watch([map, () => props.visibility, showHazard, showRoads, showRoute, showDestinations, showObservations],
  ([instance, visibility, hazard, roads, route, destinations, observations]) => {
  if (!instance) return
  for (const [ids, visible] of [
    [['hazard', 'navigation-hazard-hatch', 'navigation-hazard-outline', 'future-hazard-hatch', 'future-hazard-outline'], hazard],
    [['road-clock'], roads],
    [['route-access', 'route-alternative', 'route-alternative-walk', 'route-outline', 'route', 'route-risk', 'route-walk',
      'comparison-blockers', 'navigation-origin'], route],
    [['destinations'], destinations],
    [['observation-area', 'observation-point'], observations],
  ] as const) {
    for (const id of ids) if (instance.getLayer(id)) instance.setLayoutProperty(id, 'visibility', !visibility || visible ? 'visible' : 'none')
  }
})

watch([map, () => props.visibility, tilted], ([instance, visibility, tilt]) => {
  const pitch = visibility && tilt ? 48 : 0
  if (instance && instance.getPitch() !== pitch) instance.easeTo({ pitch, duration: 300 })
})
watch(() => props.active, (active) => { if (!active) visibilityOpen.value = false })
watch(() => props.visibility, (visibility) => { if (!visibility) visibilityOpen.value = false })
watch([map, () => props.selecting], ([instance, selecting]) => {
  if (instance) instance.getCanvas().style.cursor = selecting ? 'crosshair' : ''
})

watch([map, () => props.data, () => props.bounds, () => props.offset, () => props.roadOffset, () => props.route, bearing,
  () => props.deadlineTime, () => props.deadlineNode, () => props.visibility, () => props.access, () => props.routeRisk, () => props.blockers,
  () => props.travelMode, () => props.alternative], () => {
  map.value?.getSource<GeoJSONSource>(forecastSource)?.setData(
    mapFeatures(props.data, props.offset, props.route, props.data ? undefined : props.bounds, bearing.value,
      props.roadOffset, props.deadlineTime, props.deadlineNode, props.visibility, props.access, props.routeRisk, props.blockers,
      props.travelMode, props.alternative),
  )
})

// Width of the citizen card docked over the right side of a wide navigation map (calm.css, min-width: 900px).
function navigationPanelWidth(width: number) {
  return width >= 900 ? Math.min(width * .42, 600) : 0
}

const forecastBounds = computed(() => props.data?.manifest.bounds ?? props.bounds)
watch([map, () => props.active, forecastBounds, () => props.route, routeUp, visibilityPanel, () => props.destination, mapSize],
  ([instance, active, bounds, route, follow, panel, destination], previous, onCleanup) => {
  if (!instance || !active) return
  instance.resize()
  const container = instance.getContainer()
  if (!container.clientWidth || !container.clientHeight) {
    // The map is still hidden (v-show) when the workspace switches; fitting a 0×0 canvas leaves the view zoomed out.
    const retry = () => {
      if (!container.clientWidth || !container.clientHeight) return
      instance.off('resize', retry)
      frame()
    }
    instance.on('resize', retry)
    onCleanup(() => instance.off('resize', retry))
    return
  }
  frame()
  function frame() {
    if (!instance) return
    const origin = route?.coordinates[0]
    if (props.navigation && route && origin) {
      const routeBounds = new LngLatBounds(origin, origin)
      for (const position of route.coordinates) routeBounds.extend(position)
      for (const position of props.access?.coordinates ?? []) routeBounds.extend(position)
      if (mockMode) {
        for (const { geometry } of currentHazards.value) {
          const positions = geometry.type === 'Polygon' ? geometry.coordinates.flat() : geometry.coordinates.flat(2)
          for (const position of positions) routeBounds.extend([position[0]!, position[1]!])
        }
      }
      const heading = follow ? bearing.value ?? 0 : 0
      const rotationChanged = previous[4] !== follow && previous[3] === route
      const { clientWidth: width, clientHeight: height } = instance.getContainer()
      const side = Math.min(width * .13, 48)
      const vertical = Math.min(height * .16, 64)
      const padding = { top: vertical, bottom: vertical, left: side, right: navigationPanelWidth(width) || side }
      const camera = instance.cameraForBounds(routeBounds, { bearing: heading, padding, maxZoom: 15.5 })
      instance.easeTo({ ...camera, bearing: heading, duration: rotationChanged ? 300 : 0 })
    } else if (bounds && props.visibility && props.data) {
      const detail = new LngLatBounds()
      for (const item of props.data.layers) {
        if (item.role === 'hazard_forecast') {
          for (const { geometry } of item.features) {
            const positions = geometry.type === 'Polygon' ? geometry.coordinates.flat() : geometry.coordinates.flat(2)
            for (const position of positions) detail.extend([position[0]!, position[1]!])
          }
        }
        if (item.role === 'evacuation_points') {
          for (const point of item.features) detail.extend([point.geometry.coordinates[0]!, point.geometry.coordinates[1]!])
        }
      }
      for (const position of route?.coordinates ?? []) detail.extend(position)
      const { clientWidth: width, clientHeight: height } = instance.getContainer()
      const side = Math.min(width * .14, 52)
      const top = Math.min(height * .14, 36)
      const bottom = Math.min(height * .65, (panel?.offsetHeight ?? 0) + top)
      instance.fitBounds(detail.isEmpty() ? bounds : detail, { padding: { top, right: side, bottom, left: side }, maxZoom: 15, duration: 0 })
    } else if (bounds) {
      const { clientWidth, clientHeight } = instance.getContainer()
      instance.fitBounds(bounds, { padding: Math.min(clientWidth, clientHeight, 320) / 10, maxZoom: 14, duration: 0 })
    } else if (props.navigation && destination) {
      const width = instance.getContainer().clientWidth
      instance.easeTo({ center: destination.position.coordinates, bearing: 0,
        zoom: Math.max(instance.getZoom(), 13),
        offset: [width >= 740 ? -Math.max(152, Math.min(width * .175, 304)) : 0, 0], duration: 0 })
    }
  }
}, { flush: 'post' })

watch([map, currentHazards, showHazard, () => props.visibility], ([instance, hazards, hazardVisible, visibility], _, onCleanup) => {
  if (!instance || !hazards.length || (visibility && !hazardVisible)) return
  const geometry = hazards[0]!.geometry
  const ring = geometry.type === 'Polygon' ? geometry.coordinates[0] : geometry.coordinates[0]?.[0]
  if (!ring?.length) return
  const bounds = new LngLatBounds()
  for (const point of ring) bounds.extend([point[0]!, point[1]!])
  const tag = document.createElement('span')
  tag.className = 'map-hazard-tag'
  tag.textContent = tr('Fire zone')
  const marker = new Marker({ element: tag, anchor: 'bottom', offset: [0, props.navigation ? -4 : -27] })
    .setLngLat(bounds.getCenter()).addTo(instance)
  onCleanup(() => marker.remove())
})

watch([map, () => props.route], ([instance, route]) => {
  if (!instance || !props.navigation) return
  for (const id of ['road-clock', 'observation-point', 'observation-area']) {
    instance.setLayoutProperty(id, 'visibility', route ? 'none' : 'visible')
  }
})

watch([map, () => props.data, () => props.destination, () => props.visibility && !showRoads.value, () => props.destinationAtRisk, mapSize],
  ([instance, data, destination, roadsHidden, atRisk], _, onCleanup) => {
  if (!instance) return
  const markers: Marker[] = []
  onCleanup(() => markers.forEach((marker) => marker.remove()))
  if ((props.navigation || atRisk) && destination) {
    const tag = document.createElement('span')
    tag.className = atRisk ? 'map-destination-tag map-destination-tag--risk' : 'map-destination-tag'
    tag.textContent = atRisk ? destination.name + ' (at risk)' : destination.name
    const width = instance.getContainer().clientWidth
    // Keep the label clear of the citizen card, which covers the right side of a wide navigation map.
    const visibleWidth = props.navigation ? width - navigationPanelWidth(width) : width
    tag.style.maxWidth = `min(17rem, ${visibleWidth * .6}px)`
    const position = destination.position.coordinates
    const marker = new Marker({ element: tag, anchor: 'bottom', offset: [0, -8] })
      .setLngLat(position).addTo(instance)
    markers.push(marker)
    const inset = tag.offsetWidth / 2 + 6
    const placeLabel = () => {
      const { x } = instance.project(marker.getLngLat())
      const center = Math.max(inset, Math.min(visibleWidth - inset, x))
      const offset = x >= 0 && x <= width ? Math.round(center - x) : 0
      if (marker.getOffset().x !== offset) marker.setOffset([offset, -8])
    }
    placeLabel()
    instance.on('move', placeLabel)
    onCleanup(() => instance.off('move', placeLabel))
  }
  if (!props.dark || props.navigation || roadsHidden) return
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
    <MapView :label="label" :dark="darkMap" :centered="navigation && Boolean(route) && !selecting" @ready="ready" />
    <template v-if="map && visibility">
      <button ref="visibility-trigger" type="button" class="map-visibility-trigger" :aria-expanded="visibilityOpen" aria-controls="operator-visibility"
        @click="visibilityOpen = !visibilityOpen"><i class="map-eye" aria-hidden="true" /> {{ tr('Visibility') }}</button>
      <section v-if="visibilityOpen" id="operator-visibility" ref="visibility-panel" class="map-visibility" aria-labelledby="visibility-heading"
        @keydown.esc.stop="closeVisibility">
        <header>
          <h2 id="visibility-heading"><i class="map-eye" aria-hidden="true" /> {{ tr('Visibility') }}</h2>
          <button type="button" :aria-label="tr('Close visibility')" @click="closeVisibility">×</button>
        </header>
        <div class="map-visibility-columns">
          <section>
            <h3>{{ tr('Map') }}</h3>
            <div class="map-view-mode" role="group" :aria-label="tr('Map view')">
              <button type="button" :aria-pressed="!tilted" @click="tilted = false">2D</button>
              <button type="button" :aria-pressed="tilted" @click="tilted = true">3D</button>
            </div>
            <label v-if="hazardLayer" class="visibility-switch">{{ tr('Forecast hazard') }}<input v-model="showHazard" type="checkbox" /></label>
            <label v-if="hasObservations" class="visibility-switch">{{ tr('Observations') }}<input v-model="showObservations" type="checkbox" /></label>
            <template v-if="manifest">
              <label class="map-frame">{{ tr('Forecast frame') }} · {{ frameTime }} UTC
                <input type="range" min="0" :max="manifest.forecast_horizon_s" :step="manifest.forecast_step_s" :value="offset"
                  @input="playing = false; emit('frame', Number(($event.target as HTMLInputElement).value))" />
              </label>
              <div class="visibility-playback">
                <button type="button" @click="togglePlayback">{{ tr(playing ? 'Pause' : 'Play') }}</button>
                <div class="map-view-mode" role="group" :aria-label="tr('Playback speed')">
                  <button v-for="rate in [1, 2, 4]" :key="rate" type="button" :aria-pressed="speed === rate" @click="speed = rate">{{ rate }}×</button>
                </div>
              </div>
            </template>
          </section>
          <section>
            <h3>{{ tr('Roads') }}</h3>
            <label v-if="hasRoads" class="visibility-switch">{{ tr('Road Clock') }}<input v-model="showRoads" type="checkbox" /></label>
            <p v-else>{{ tr('Road Clock data is unavailable for this forecast.') }}</p>
            <ul v-if="hasRoads && showRoads">
              <li v-for="{ color, label: description } in roadLegend" :key="description">
                <i :style="{ backgroundColor: color }" aria-hidden="true" />{{ tr(description) }}
              </li>
            </ul>
          </section>
          <section>
            <h3>{{ tr('Evacuation') }}</h3>
            <label v-if="hasDestinations" class="visibility-switch">{{ tr('Evacuation points') }}<input v-model="showDestinations" type="checkbox" /></label>
            <label v-if="route" class="visibility-switch">{{ tr(routeName) }}<input v-model="showRoute" type="checkbox" /></label>
            <ul v-if="route && showRoute"><li><i class="operator-route-swatch" :class="{ 'route-swatch--walk': walking }" aria-hidden="true" />{{ tr(walking ? 'On foot' : 'By car') }}</li></ul>
            <p v-if="deadlineTime">{{ tr(deadlinesName) }}</p>
            <p v-if="!hasDestinations && !route">{{ tr('No route or evacuation points are available.') }}</p>
          </section>
        </div>
      </section>
    </template>
    <button v-if="map && selecting" type="button" class="route-orientation" @click="selectCenter">{{ tr('Use map center') }}</button>
    <template v-if="map && darkMap">
      <button v-if="navigation && bearing !== undefined && !selecting" type="button" class="route-orientation"
        :aria-label="tr('Orient to the initial route segment')" :aria-pressed="routeUp" @click="routeUp = !routeUp">
        {{ tr(routeUp ? 'Route start up' : 'North up') }}
      </button>
      <ul v-if="navigation && (route || hasHazard)" class="route-map-key" :aria-label="tr('Map layers')">
        <li v-if="route"><i :class="{ 'route-swatch--walk': walking }" :style="{ '--route-color': routeColor(routeRisk) }" aria-hidden="true" /> {{ tr(routeName) }}</li>
        <li v-if="deadlineTime"><i :style="{ backgroundColor: deadlineLegend.deadline_open.color }" aria-hidden="true" /> {{ tr(deadlinesName) }}</li>
        <li v-if="hasHazard"><i class="hazard-swatch" aria-hidden="true" /> {{ tr('Forecast hazard') }}</li>
      </ul>
    </template>
    <p v-if="bounds && map && !hasHazard && !route" class="scenario-extent-key">{{ tr('Scenario area') }}</p>
  </div>
</template>

<style scoped>
.forecast-map--dark { position: relative; }
.map-visibility-trigger, .map-visibility button {
  min-height: 38px;
  padding: .35rem .65rem;
  border: 1px solid #5d7b90;
  border-radius: .65rem;
  color: #f3f8ff;
  background: #102536;
  font: inherit;
  font-weight: 700;
  cursor: pointer;
}
.map-visibility-trigger { position: absolute; top: .65rem; right: 3.25rem; display: flex; gap: .55rem; align-items: center; }
.map-eye { display: inline-grid; place-items: center; width: 1.3em; height: .75em; border: 2px solid currentColor; border-radius: 80% 20%; transform: rotate(42deg); }
.map-eye::after { content: ''; width: .28em; height: .28em; border-radius: 100%; background: currentColor; }
.map-visibility {
  position: absolute;
  z-index: 2;
  inset: auto 0 0;
  max-height: 68%;
  overflow: auto;
  padding: .85rem clamp(.8rem, 3vw, 2.5rem) 1.25rem;
  color: #f2f8ff;
  background: linear-gradient(160deg, #162f40f8, #071a27fd 70%);
  border: 1px solid #456479;
  border-radius: 1.3rem 1.3rem 0 0;
  box-shadow: 0 -.6rem 2.5rem #010a137d;
}
.map-visibility::before { content: ''; position: absolute; top: .55rem; left: 50%; width: 3.75rem; height: .32rem; transform: translateX(-50%); border-radius: 1rem; background: #8094a3; }
.map-visibility h2, .map-visibility h3, .map-visibility p { margin: 0; }
.map-visibility h3 { font-size: 1.2rem; }
.map-visibility p { color: #b9cad8; }
.map-visibility header { display: flex; align-items: center; justify-content: space-between; gap: 1rem; }
.map-visibility header h2 { display: flex; align-items: center; gap: .6rem; font-size: 1.4rem; }
.map-visibility header button { min-width: 42px; font-size: 1.55rem; line-height: 1; border: 0; background: transparent; }
.map-visibility-columns { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); margin-top: .45rem; }
.map-visibility-columns section { min-width: 0; display: grid; align-content: start; gap: .35rem; padding-inline: clamp(.8rem, 2.5vw, 2.4rem); }
.map-visibility-columns section + section { border-left: 1px solid #4b6376; }
.map-visibility-columns section:first-child { padding-left: 0; }
.map-visibility-columns section:last-child { padding-right: 0; }
.map-visibility-columns :is(label, li) { display: flex; align-items: center; gap: .65rem; }
.map-visibility-columns label { min-height: 38px; cursor: pointer; }
.visibility-switch { justify-content: space-between; border-bottom: 1px solid #41586c; }
.visibility-switch input {
  appearance: none;
  width: 2.65rem;
  height: 1.4rem;
  padding: .1rem;
  display: flex;
  align-items: center;
  justify-content: start;
  flex: none;
  border: 1px solid #678499;
  border-radius: 1rem;
  background: #304b5f;
  cursor: pointer;
}
.visibility-switch input::before { content: ''; width: 1.05rem; height: 1.05rem; border-radius: 50%; background: #fff; }
.visibility-switch input:checked { justify-content: end; background: #32d97a; border-color: #5ff997; }
.map-frame { flex-wrap: wrap; }
.map-frame input { flex-basis: 100%; width: 100%; accent-color: #199bff; }
.visibility-playback { display: flex; gap: .45rem; }
.visibility-playback .map-view-mode { flex: 1; }
.map-visibility-columns ul { display: grid; gap: .55rem; margin: .25rem 0 0; padding: 0; list-style: none; }
.map-visibility-columns li i { flex: 0 0 clamp(2.25rem, 7vw, 6rem); height: .45rem; border-radius: 1rem; }
.operator-route-swatch { background: #61daf7; }
.map-view-mode { display: flex; overflow: hidden; border: 1px solid #698394; border-radius: .65rem; }
.map-view-mode button { flex: 1; border: 0; border-radius: 0; }
.map-view-mode button + button { border-left: 1px solid #4a6376; }
.map-view-mode button[aria-pressed="true"] { background: #0788eb; }
@media (max-width: 720px) {
  .map-visibility-columns { grid-template-columns: 1fr; gap: .65rem; }
  .map-visibility-columns section { padding: .45rem 0 0; }
  .map-visibility-columns section + section { border: 0; border-top: 1px solid #4b6376; }
}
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
.route-map-key { bottom: 2.25rem; left: .55rem; display: flex; flex-wrap: wrap; gap: .2rem .65rem; list-style: none; padding: .25rem .5rem; font-size: .75rem; }
.route-map-key li { display: flex; align-items: center; gap: .5rem; }
.route-map-key i { display: inline-block; width: 1.15rem; height: .45rem; border-radius: .15rem; }
.route-swatch { background: #62f5cb; }
.route-map-key i[style*='--route-color'] { background: var(--route-color); }
.route-map-key i.route-swatch--walk, .operator-route-swatch.route-swatch--walk {
  background: radial-gradient(circle, var(--route-color, #61daf7) 0 .17rem, transparent .18rem) 0 50% / .45rem .45rem repeat-x;
}
.hazard-swatch { background: repeating-linear-gradient(135deg, #ff5148 0 2px, #3d2424 2px 5px); }
:deep(.map-road-time), :deep(.map-destination-tag), :deep(.map-hazard-tag) {
  border: 1px solid #9aabad;
  border-radius: .35rem;
  background: #141b1df2;
  color: #f4f7f7;
  padding: .15rem .4rem;
  font-size: .75rem;
  font-weight: 700;
  line-height: 1.25;
}
:deep(.map-road-time) { border-color: #ffc924; color: #ffc924; font-variant-numeric: tabular-nums; }
:deep(.map-destination-tag) { max-width: min(48vw, 17rem); border: 2px solid #62f5cb; color: #a4ffe8; padding: .3rem .53rem; font-size: clamp(.8rem, 1.5vw, 1.35rem); overflow-wrap: anywhere; }
:deep(.map-destination-tag::before) { content: '⚑'; margin-inline-end: .25rem; }
:deep(.map-hazard-tag) { padding: .23rem .6rem; font-size: clamp(.8rem, 1.4vw, 1.35rem); background: #671914; border: 1.5px solid #ff6256; color: #fff5f2; }
:deep(.map-destination-tag--risk) { border-color: #ec7772; color: #ffd7d4; }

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
