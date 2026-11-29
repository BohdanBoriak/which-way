<script setup lang="ts">
import { useTemplateRef } from 'vue'
import { tr } from '../shared/locale'
import { riskLabels } from '../api/routeRisk'
import type { RouteRiskLevel, TravelMode } from '../api/types'
import { modeHeadings, type TravelOption } from './travelOptions'

defineProps<{
  title: string
  distance: string
  duration: string
  confirming: boolean
  riskLevel: RouteRiskLevel
  riskReason: string
  guidance?: string[]
  mode?: TravelMode
  options?: TravelOption[]
  arrival?: string
  attachment?: string
  // Compact road-type line, e.g. "2.3 km road · 0.8 km track". Fire distances stay in Details.
  roads?: string
  // "Unverified destination" or "Safe point · unverified"; empty when the destination is verified or a demonstration.
  verification?: string
}>()
const blockedText = (reason: string) =>
  reason ? `Not recommended: ${reason.charAt(0).toLowerCase()}${reason.slice(1).replace(/\.$/, '')}. Follow official instructions.`
    : 'Not recommended. Follow official instructions.'
defineEmits<{ steps: []; closeSteps: []; begin: []; arrival: []; start: []; details: []; mode: [mode: TravelMode] }>()
const heading = useTemplateRef('heading')
defineExpose({ focusHeading: () => heading.value?.focus({ preventScroll: true }) })
</script>

<template>
  <div class="route-card">
    <template v-if="guidance">
      <div class="route-guidance-header">
        <h1 id="citizen-title" ref="heading" tabindex="-1">{{ tr('Route guidance') }}</h1>
        <button type="button" class="route-close" @click="$emit('closeSteps')">{{ tr('Close') }}</button>
      </div>
      <ol class="route-guidance-list">
        <li v-for="step in guidance" :key="step">{{ step }}</li>
      </ol>
      <section class="route-risk" :data-risk="riskLevel" aria-label="Route risk">
        <strong>{{ riskLabels[riskLevel] }}</strong>
        <p v-if="riskReason">{{ riskReason }}</p>
      </section>
      <p class="route-guidance-note">{{ tr('Follow official instructions from emergency services.') }}</p>
      <!-- An unsafe route stays reviewable but can never be started. -->
      <template v-if="riskLevel === 'unsafe'">
        <button type="button" class="route-cta" disabled aria-describedby="route-blocked">{{ tr('Start route') }}</button>
        <p id="route-blocked" class="route-blocked">{{ blockedText(riskReason) }}</p>
      </template>
      <button v-else type="button" class="route-cta" @click="$emit('begin')">{{ tr('Start route') }}</button>
    </template>
    <template v-else>
    <h1 id="citizen-title" ref="heading" tabindex="-1">{{ title }}</h1>
    <p v-if="verification" class="route-verification">{{ verification }}</p>
    <div class="route-trip">
      <span v-if="(mode ?? 'driving') === 'driving'" class="route-car" aria-hidden="true"><i /></span>
      <span v-else class="route-walk" aria-hidden="true" />
      <div>
        <strong>{{ tr(modeHeadings[mode ?? 'driving']) }} · {{ distance }} · {{ duration }}<template v-if="arrival"> · {{ arrival }}</template></strong>
        <p v-if="roads" class="route-roads">{{ roads }}</p>
        <p v-if="attachment" class="route-attachment">{{ attachment }}</p>
      </div>
    </div>
    <div v-if="options?.length" class="route-modes" role="group" :aria-label="tr('Travel mode')">
      <button v-for="option in options" :key="option.mode" type="button" class="route-mode" :data-risk="option.level"
        :aria-pressed="option.mode === mode" :disabled="!option.available || (confirming && option.mode !== mode)"
        @click="$emit('mode', option.mode)">
        <strong>{{ tr(option.name) }}<template v-if="option.note"> · {{ tr(option.note) }}</template><template v-if="option.distance"> · {{ option.distance }}</template><template v-if="option.duration"> · {{ option.duration }}</template></strong>
        <small>{{ tr(option.label) }}<template v-if="option.mode !== mode && option.reason && option.level !== 'safe'"> · {{ option.reason }}</template></small>
      </button>
    </div>
    <section class="route-risk" :data-risk="riskLevel" aria-label="Route risk">
      <strong>{{ riskLabels[riskLevel] }}</strong>
      <p v-if="riskReason">{{ riskReason }}</p>
    </section>
    <button v-if="confirming" type="button" class="route-cta" @click="$emit('arrival')">{{ tr('Confirm arrival') }}</button>
    <button v-else type="button" class="route-cta" @click="$emit('steps')">
      Steps
    </button>
    <div class="route-links">
      <button type="button" @click="$emit('start')">{{ tr('Change starting point') }}</button>
      <button type="button" aria-haspopup="dialog" @click="$emit('details')">Details</button>
    </div>
    </template>
  </div>
</template>

<style scoped>
.route-card { display: grid; gap: clamp(.6rem, 1.4vw, 1.15rem); }
.route-card h1 { margin: 0; font-size: clamp(1.35rem, 2.5vw, 2.6rem); font-weight: 800; line-height: 1.08; overflow-wrap: anywhere; }
.route-risk { border-inline-start: .25rem solid; padding: .45rem .65rem; background: #0b1c26; text-align: start; }
.route-risk p { margin: .2rem 0 0; color: #e6edf2; }
.route-risk[data-risk='safe'] { color: #8ad7bb; }
.route-risk[data-risk='caution'] { color: #efc578; }
.route-risk[data-risk='unsafe'] { color: #ffaaa5; }
.route-guidance-header { display: flex; align-items: start; justify-content: space-between; gap: .55rem; text-align: start; }
.route-guidance-header h1 { font-size: clamp(1.35rem, 2.55vw, 2.5rem); }
.route-close { padding: .35rem .65rem; color: inherit; background: #102333; border: 1px solid #405e73; border-radius: .55rem; }
.route-guidance-list { margin: 0; padding-inline-start: 1.25rem; text-align: start; }
.route-guidance-list li + li { margin-top: .35rem; }
.route-guidance-note { text-align: start; }
.route-blocked { margin: 0; color: #ffaaa5; text-align: start; }
.route-verification { margin: -.3rem 0 0; color: #efc578; }
.route-card .route-cta:disabled { cursor: not-allowed; opacity: .55; }
.route-trip { display: flex; align-items: start; gap: 1rem; border-top: 1px solid #486172; padding-top: clamp(.6rem, 1.25vw, 1.15rem); }
.route-trip strong { display: block; font-size: clamp(1rem, 1.75vw, 1.5rem); line-height: 1.22; }
.route-trip p { margin: .2rem 0 0; color: #afc0d2; font-size: clamp(1rem, 1.9vw, 1.8rem); line-height: 1.2; }
.route-trip .route-roads, .route-trip .route-attachment { font-size: clamp(.875rem, 1.4vw, 1.2rem); }
.route-car { width: 1.5rem; height: .95rem; flex: 0 0 auto; margin-top: .38rem; border: 2px solid #f5f9ff; border-radius: .28rem; position: relative; }
.route-car::before { content: ''; position: absolute; inset: -.39rem .14rem .52rem; border: 2px solid #f5f9ff; border-radius: .3rem .3rem 0 0; background: #10202f; }
.route-car i { position: absolute; inset: auto .2rem -.18rem; height: .22rem; border-inline: .22rem solid #f5f9ff; }
.route-card button { min-height: 44px; cursor: pointer; font: inherit; }
.route-walk { width: 1.5rem; height: .95rem; flex: 0 0 auto; margin-top: .45rem; background: radial-gradient(circle, #f5f9ff 0 .16rem, transparent .17rem) 0 50% / .5rem .5rem repeat-x; }
.route-modes { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem; }
.route-card .route-mode {
  display: grid; gap: .1rem; align-content: start; min-width: 0; padding: .45rem .6rem; text-align: start;
  color: #e6edf2; background: transparent; border: 1px solid #405e73; border-radius: .7rem;
}
.route-mode strong { font-size: 1rem; }
.route-mode small { color: #afc0d2; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.route-mode[data-risk='safe'] small { color: #8ad7bb; }
.route-mode[data-risk='caution'] small { color: #efc578; }
.route-mode[data-risk='unsafe'] small { color: #ffaaa5; }
.route-card .route-mode[aria-pressed='true'] { background: #102333; border-color: #91d7c1; box-shadow: inset 0 0 0 1px #91d7c1; }
.route-card .route-mode:disabled { cursor: default; opacity: .6; }
.route-card .route-cta {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: .85rem;
  min-height: 2.75rem;
  padding: .45rem .7rem;
  color: #00231f;
  background: #91d7c1;
  border: 1px solid #91d7c1;
  border-radius: clamp(.7rem, 1.4vw, 1.4rem);
  font-size: clamp(1rem, 1.5vw, 1.35rem);
  font-weight: 850;
  letter-spacing: -.025em;
}
.route-cta span { width: .52em; height: .52em; border: solid currentColor; border-width: .09em .09em 0 0; transform: rotate(45deg); }
.route-links { display: flex; flex-wrap: wrap; align-items: center; gap: 0 .9rem; }
.route-links button { padding: 0; color: #e5f0fa; background: transparent; border: 0; text-decoration: underline; text-underline-offset: .22em; font-size: clamp(.9rem, 1.65vw, 1.45rem); }
.route-links button:last-child { color: #abbfce; font-size: .875rem; }
@media (width < 900px) {
  .route-card { text-align: center; gap: .85rem; }
  .route-trip { display: block; border: 0; padding: 0; }
  .route-trip strong { font-weight: 600; }
  .route-car, .route-walk, .route-cta span { display: none; }
  .route-links { justify-content: center; }
}
</style>
