<script setup lang="ts">
// Shared MapLibre map. Operator and Citizen views add their own layers via the `ready` event.
import { MapLibreMap, NavigationControl, setWorkerUrl, type LngLatLike, type StyleSpecification } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { DEFAULT_CENTER, DEFAULT_STYLE_URL, DEFAULT_ZOOM } from './config'

// MapLibre 6 resolves its worker relative to its own module, which breaks after Vite bundling.
// Pointing it at the asset that Vite emits works in both dev and production builds.
setWorkerUrl(workerUrl)

const props = withDefaults(
  defineProps<{
    styleUrl?: string
    center?: LngLatLike
    zoom?: number
    label?: string
    offline?: boolean
  }>(),
  {
    styleUrl: DEFAULT_STYLE_URL,
    center: () => DEFAULT_CENTER,
    zoom: DEFAULT_ZOOM,
    label: 'Map',
  },
)

const emit = defineEmits<{ ready: [map: MapLibreMap] }>()

const container = ref<HTMLDivElement | null>(null)
const map = shallowRef<MapLibreMap | null>(null)
const error = ref<string | null>(null)
const basemapNotice = ref(false)
const backgroundStyle: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: 'background', type: 'background', paint: { 'background-color': '#e8edf0' } }],
}

onMounted(() => {
  if (!container.value) return
  try {
    let mapLoaded = false
    let backgroundOnly = props.offline
    const instance = new MapLibreMap({
      container: container.value,
      style: backgroundOnly ? backgroundStyle : props.styleUrl,
      center: props.center,
      zoom: props.zoom,
    })
    instance.addControl(new NavigationControl(), 'top-right')
    instance.on('load', () => {
      mapLoaded = true
      error.value = null
      emit('ready', instance)
    })
    instance.on('error', () => {
      if (mapLoaded) return
      if (backgroundOnly) {
        error.value = 'The map could not be loaded.'
        return
      }
      backgroundOnly = true
      basemapNotice.value = true
      instance.setStyle(backgroundStyle, { diff: false })
    })
    map.value = instance
  } catch (cause) {
    console.error('Map initialization failed', cause)
    error.value = 'The map could not be displayed. WebGL may be unavailable in this browser.'
  }
})

onBeforeUnmount(() => {
  map.value?.remove()
  map.value = null
})

defineExpose({ map })
</script>

<template>
  <div class="map-view">
    <div ref="container" class="map-view__canvas" role="region" :aria-label="label" />
    <p v-if="error" class="map-view__error" role="alert">{{ error }}</p>
    <p v-else-if="basemapNotice" class="map-view__notice" role="status">Basemap unavailable</p>
  </div>
</template>

<style scoped>
.map-view {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 240px;
}

.map-view__canvas {
  position: absolute;
  inset: 0;
}

.map-view__error {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  margin: 0;
  padding: var(--space-4);
  background: var(--color-surface-muted);
  color: var(--color-danger);
  text-align: center;
}

.map-view__notice {
  position: absolute;
  bottom: var(--space-3);
  left: var(--space-3);
  margin: 0;
  padding: var(--space-1) var(--space-2);
  background: var(--color-surface);
  font-size: var(--font-size-sm);
}
</style>
