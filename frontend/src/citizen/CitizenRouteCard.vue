<script setup lang="ts">
import { useTemplateRef } from 'vue'
import { tr } from '../shared/locale'
import { riskLabels } from '../api/routeRisk'
import type { RouteRiskLevel } from '../api/types'

defineProps<{
  title: string
  duration: string
  confirming: boolean
  riskLevel: RouteRiskLevel
  riskReason: string
  guidance?: string[]
}>()
defineEmits<{ steps: []; closeSteps: []; begin: []; arrival: []; start: []; details: [] }>()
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
      <p class="route-guidance-note">{{ tr('Follow official instructions from emergency services.') }}</p>
      <button type="button" class="route-cta" @click="$emit('begin')">{{ tr('Start route') }}</button>
    </template>
    <template v-else>
    <h1 id="citizen-title" ref="heading" tabindex="-1">{{ title }}</h1>
    <div class="route-trip">
      <span class="route-car" aria-hidden="true"><i /></span>
      <div>
        <strong>{{ tr('By car') }} · {{ duration }}</strong>
      </div>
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
.route-trip { display: flex; align-items: start; gap: 1rem; border-top: 1px solid #486172; padding-top: clamp(.6rem, 1.25vw, 1.15rem); }
.route-trip strong { display: block; font-size: clamp(1rem, 2.05vw, 2rem); line-height: 1.15; }
.route-trip p { margin: .2rem 0 0; color: #afc0d2; font-size: clamp(1rem, 1.9vw, 1.8rem); line-height: 1.2; }
.route-trip .route-attachment { font-size: clamp(.875rem, 1.4vw, 1.2rem); }
.route-car { width: 1.5rem; height: .95rem; flex: 0 0 auto; margin-top: .38rem; border: 2px solid #f5f9ff; border-radius: .28rem; position: relative; }
.route-car::before { content: ''; position: absolute; inset: -.39rem .14rem .52rem; border: 2px solid #f5f9ff; border-radius: .3rem .3rem 0 0; background: #10202f; }
.route-car i { position: absolute; inset: auto .2rem -.18rem; height: .22rem; border-inline: .22rem solid #f5f9ff; }
.route-card button { min-height: 44px; cursor: pointer; font: inherit; }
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
  .route-car, .route-cta span { display: none; }
  .route-links { justify-content: center; }
}
</style>
