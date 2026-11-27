<script setup lang="ts">
import MapView from '../map/MapView.vue'
import BackendStatus from '../shared/BackendStatus.vue'
import PrototypeNotice from '../shared/PrototypeNotice.vue'
</script>

<template>
  <div class="operator">
    <header class="operator__header">
      <h1 class="operator__title">WHICH WAY · Operator Dashboard</h1>
      <BackendStatus />
    </header>
    <PrototypeNotice />
    <main class="operator__body">
      <aside class="operator__panel" aria-label="Incident panel">
        <h2>Incident</h2>
        <p class="operator__empty">
          No forecast loaded. Incident, forecast, and Road Clock data will appear here once the
          backend API contract is available.
        </p>
      </aside>
      <MapView class="operator__map" label="Operator map" />
    </main>
  </div>
</template>

<style scoped>
.operator {
  display: flex;
  flex-direction: column;
  height: 100dvh;
}

.operator__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: var(--space-3) var(--space-4);
  border-bottom: 1px solid var(--color-border);
  background: var(--color-surface);
}

.operator__title {
  margin: 0;
  font-size: var(--font-size-lg);
}

.operator__body {
  display: grid;
  grid-template-columns: minmax(280px, 360px) 1fr;
  flex: 1;
  min-height: 0;
}

.operator__panel {
  padding: var(--space-4);
  border-right: 1px solid var(--color-border);
  background: var(--color-surface);
  overflow-y: auto;
}

.operator__panel h2 {
  margin-top: 0;
  font-size: var(--font-size-md);
}

.operator__empty {
  color: var(--color-text-muted);
}

@media (max-width: 768px) {
  .operator__body {
    grid-template-columns: 1fr;
    grid-template-rows: auto 1fr;
  }

  .operator__panel {
    border-right: 0;
    border-bottom: 1px solid var(--color-border);
  }
}
</style>
