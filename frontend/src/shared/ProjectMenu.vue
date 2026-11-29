<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, useId, useTemplateRef } from 'vue'
import { speedAssumptions } from './routeMetrics'

defineProps<{ operator?: boolean; training?: boolean; satelliteStatus?: string; satelliteAttribution?: string }>()

const open = ref(false)
const trigger = useTemplateRef('trigger')
const root = useTemplateRef('root')
const panelId = useId()

function close() {
  open.value = false
  trigger.value?.focus()
}

function outside(event: MouseEvent) {
  if (open.value && event.target instanceof Node && !root.value?.contains(event.target)) close()
}

function escape(event: KeyboardEvent) {
  if (open.value && event.key === 'Escape') {
    event.preventDefault()
    close()
  }
}

onMounted(() => {
  document.addEventListener('click', outside)
  document.addEventListener('keydown', escape)
})
onBeforeUnmount(() => {
  document.removeEventListener('click', outside)
  document.removeEventListener('keydown', escape)
})
</script>

<template>
  <div ref="root" class="project-menu">
    <button ref="trigger" class="project-menu__trigger" type="button" :aria-expanded="open" :aria-controls="panelId"
      @click="open ? close() : open = true">
      <span aria-hidden="true">☰</span> Menu
    </button>
    <nav v-show="open" :id="panelId" class="project-menu__panel" aria-label="Project menu">
      <details>
        <summary>How to use</summary>
        <ol v-if="operator">
          <li>Open or create an incident.</li>
          <li>Run a forecast.</li>
          <li>Compare Car and Walk routes.</li>
        </ol>
        <ol v-else>
          <li>Use your location or choose a point on the map.</li>
          <li>Get a route when one is available.</li>
          <li>Choose Car or Walk and check the route risk.</li>
        </ol>
      </details>
      <details>
        <summary>Data sources</summary>
        <ul>
          <li><a href="https://firms.modaps.eosdis.nasa.gov/" target="_blank" rel="noopener noreferrer">NASA FIRMS</a> · VIIRS detections, last 24 hours</li>
          <li>Copernicus EMS · EMSR435 historical replay</li>
          <li>ERA5 / Open-Meteo · wind</li>
          <li>OpenStreetMap · roads and paths</li>
        </ul>
        <p v-if="satelliteStatus" role="status">{{ satelliteStatus }}</p>
        <small v-if="satelliteAttribution">{{ satelliteAttribution }}</small>
      </details>
      <details>
        <summary>Limits</summary>
        <p>Experimental model. Routes carry no safety guarantee. Satellite coverage can be incomplete.</p>
        <p>{{ speedAssumptions }}</p>
      </details>
      <details>
        <summary>Emergency</summary>
        <p><a href="tel:112">Call 112 in Ukraine</a></p>
        <p v-if="training">Call 112 only in a real emergency.</p>
        <p>Follow official instructions.</p>
      </details>
      <a v-if="operator" class="project-menu__link" href="/">Exit operator workspace</a>
      <a v-else class="project-menu__link" href="/operator">Operator login</a>
    </nav>
  </div>
</template>

<style scoped>
.project-menu { position: relative; }
.project-menu__trigger {
  min-height: 44px;
  padding: .25rem .45rem;
  border: 1px solid transparent;
  border-radius: .4rem;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: .9rem;
  white-space: nowrap;
  cursor: pointer;
}
.project-menu__trigger[aria-expanded='true'] { border-color: #577485; background: #102b3a; }
.project-menu__panel {
  position: absolute;
  z-index: 5;
  inset-block-start: calc(100% + .2rem);
  inset-inline-end: 0;
  width: min(22rem, calc(100vw - 1rem));
  max-height: min(29rem, 54dvh);
  overflow: auto;
  overscroll-behavior: contain;
  padding: .55rem .9rem;
  color: #f3f8fc;
  background: #102735;
  border: 1px solid #527082;
  border-radius: .65rem;
  box-shadow: 0 .45rem 1.4rem #030e17bb;
  font-size: .9rem;
  overflow-wrap: anywhere;
}
.project-menu__panel details + details { border-block-start: 1px solid #385568; }
.project-menu__panel summary, .project-menu__link { padding-block: .55rem; cursor: pointer; }
.project-menu__panel summary { display: list-item; }
.project-menu__panel :is(p, ol, ul) { margin: 0 0 .55rem; }
.project-menu__panel :is(ol, ul) { padding-inline-start: 1.2rem; }
.project-menu__panel a { color: #a3e3d2; text-underline-offset: .18em; }
.project-menu__link { display: block; border-block-start: 1px solid #385568; }
@media (width < 600px) {
  .project-menu { position: static; }
  .project-menu__panel { inset: 100% 0 auto; width: 100%; border-radius: 0 0 .65rem .65rem; }
}
</style>
