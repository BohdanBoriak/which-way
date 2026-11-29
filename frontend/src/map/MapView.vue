<script setup lang="ts">
import { tr } from '../shared/locale'
// Shared MapLibre map. Operator and Citizen views add their own layers via the `ready` event.
import { MapLibreMap, NavigationControl, setWorkerUrl, type LngLatLike, type StyleSpecification } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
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
    dark?: boolean
    centered?: boolean
  }>(),
  {
    styleUrl: DEFAULT_STYLE_URL,
    center: () => DEFAULT_CENTER,
    zoom: DEFAULT_ZOOM,
    label: 'Map',
  },
)

// `failed` fires when no map can be shown at all (no WebGL, or even the plain background style failed).
const emit = defineEmits<{ ready: [map: MapLibreMap]; failed: [] }>()

const container = ref<HTMLDivElement | null>(null)
const map = shallowRef<MapLibreMap | null>(null)
const error = ref<string | null>(null)
const basemapNotice = ref(false)
let initialStyleTimer: number | undefined
let resizeObserver: ResizeObserver | undefined

function colorDarkBasemap(instance: MapLibreMap) {
  for (const layer of instance.getStyle().layers) {
    const source = 'source-layer' in layer ? layer['source-layer'] : undefined
    if (layer.type === 'background') instance.setPaintProperty(layer.id, 'background-color', '#091e2c')
    if (layer.type === 'fill' && source === 'water') instance.setPaintProperty(layer.id, 'fill-color', '#0d5261')
    if (layer.type === 'fill' && source === 'building') instance.setPaintProperty(layer.id, 'fill-color', '#20394e')
    if (layer.type === 'fill' && source === 'park') instance.setPaintProperty(layer.id, 'fill-color', '#133d39')
    if (layer.type === 'line' && source === 'transportation' && !layer.id.includes('casing')) {
      instance.setPaintProperty(layer.id, 'line-color', ['match', ['get', 'class'],
        ['motorway', 'trunk', 'primary', 'secondary'], '#65819b', '#35536b'])
    }
    if (layer.type === 'symbol' && source === 'place') instance.setPaintProperty(layer.id, 'text-color', '#b6cadd')
  }
}
watch(() => props.centered, (centered) => {
  const instance = map.value
  if (!instance) return
  if (centered) {
    instance.dragPan.disable()
    instance.doubleClickZoom.disable()
    instance.keyboard.disable()
  } else {
    instance.dragPan.enable()
    instance.doubleClickZoom.enable()
    instance.keyboard.enable()
  }
  instance.scrollZoom.disable()
  instance.touchZoomRotate.disable()
  instance.scrollZoom.enable(centered ? { around: 'center' } : undefined)
  instance.touchZoomRotate.enable(centered ? { around: 'center' } : undefined)
  if (props.dark) instance.touchZoomRotate.disableRotation()
})
onMounted(() => {
  if (!container.value) return
  const backgroundStyle: StyleSpecification = {
    version: 8,
    sources: {},
    layers: [{ id: 'background', type: 'background', paint: { 'background-color': props.dark ? '#091e2c' : '#e8edf0' } }],
  }
  try {
    let mapLoaded = false
    let backgroundOnly = props.offline
    const instance = new MapLibreMap({
      container: container.value,
      style: backgroundOnly ? backgroundStyle : props.dark ? 'https://tiles.openfreemap.org/styles/dark' : props.styleUrl,
      center: props.center,
      zoom: props.zoom,
      attributionControl: { compact: true },
      dragRotate: !props.dark,
      pitchWithRotate: !props.dark,
      dragPan: !props.centered,
      doubleClickZoom: !props.centered,
      keyboard: !props.centered,
      scrollZoom: props.centered ? { around: 'center' } : true,
      touchZoomRotate: props.centered ? { around: 'center' } : true,
    })
    if (props.dark) instance.touchZoomRotate.disableRotation()
    instance.addControl(new NavigationControl({ showCompass: !props.dark }), 'top-right')
    function initializeAttribution() {
      const mapContainer = container.value
      const toggle = mapContainer?.querySelector<HTMLElement>('.maplibregl-compact-show summary')
      if (!mapContainer || !toggle) return
      if (mapContainer.clientWidth <= 740 || window.matchMedia('(pointer: coarse)').matches) toggle.click()
      instance.off('styledata', initializeAttribution)
      instance.off('sourcedata', initializeAttribution)
    }
    // Attribution becomes available with the source metadata, before the first tiles finish.
    instance.on('styledata', initializeAttribution)
    instance.on('sourcedata', initializeAttribution)
    initializeAttribution()
    function useBackground() {
      if (mapLoaded || backgroundOnly) return
      window.clearTimeout(initialStyleTimer)
      backgroundOnly = true
      basemapNotice.value = true
      instance.setStyle(backgroundStyle, { diff: false })
    }
    if (!props.offline) initialStyleTimer = window.setTimeout(useBackground, 8000)
    instance.on('load', () => {
      window.clearTimeout(initialStyleTimer)
      mapLoaded = true
      error.value = null
      if (props.dark && !backgroundOnly) colorDarkBasemap(instance)
      emit('ready', instance)
    })
    instance.on('error', () => {
      if (mapLoaded) return
      if (backgroundOnly) {
        error.value = 'The map could not be loaded.'
        emit('failed')
        return
      }
      useBackground()
    })
    map.value = instance
    if (typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => instance.resize())
      resizeObserver.observe(container.value)
    }
  } catch (cause) {
    console.error('Map initialization failed', cause)
    error.value = 'The map could not be displayed. WebGL may be unavailable in this browser.'
    emit('failed')
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  window.clearTimeout(initialStyleTimer)
  map.value?.remove()
  map.value = null
})

defineExpose({ map })
</script>

<template>
  <div class="map-view" :class="{ 'map-view--dark': dark }">
    <div ref="container" class="map-view__canvas" role="region" :aria-label="label" />
    <p v-if="error" class="map-view__error" role="alert">{{ tr(error) }}</p>
    <p v-else-if="basemapNotice" class="map-view__notice" role="status">{{ tr('Basemap unavailable') }}</p>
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

.map-view--dark {
  background: #101b20;
}

.map-view--dark :deep(.maplibregl-ctrl-group) {
  background: #142027;
  border: 1px solid #40525a;
  border-radius: .65rem;
}

.map-view--dark :deep(.maplibregl-ctrl-icon) { filter: invert(1); }
.map-view--dark :deep(.maplibregl-ctrl-group button + button) { border-color: #40525a; }
.map-view--dark :deep(.maplibregl-ctrl-group button:hover) { background: #293a42; }
.map-view--dark :deep(.maplibregl-ctrl-attrib) { background: #102536ed; color: #bdcfde; }
.map-view--dark :deep(.maplibregl-ctrl-attrib a) { color: #d5e7f3; }
.map-view--dark :deep(.maplibregl-ctrl-attrib-button) { filter: invert(1); }
.map-view--dark .map-view__notice,
.map-view--dark .map-view__error { background: #101b20; color: #eef4f5; }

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
