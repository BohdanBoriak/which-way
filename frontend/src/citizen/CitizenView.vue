<script setup lang="ts">
import MapView from '../map/MapView.vue'
import BackendStatus from '../shared/BackendStatus.vue'
import PrototypeNotice from '../shared/PrototypeNotice.vue'
</script>

<template>
  <div class="citizen">
    <header class="citizen__header">
      <h1 class="citizen__title">WHICH WAY</h1>
      <BackendStatus />
    </header>
    <PrototypeNotice />
    <main class="citizen__body">
      <MapView class="citizen__map" label="Evacuation map" />
      <section class="citizen__sheet" aria-label="Evacuation guidance">
        <p class="citizen__empty">
          No active warning for your area is loaded. Route guidance will appear here once the
          backend API contract is available.
        </p>
      </section>
    </main>
  </div>
</template>

<style scoped>
.citizen {
  display: flex;
  flex-direction: column;
  height: 100dvh;
}

.citizen__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
  background: var(--color-surface);
  border-bottom: 1px solid var(--color-border);
}

.citizen__title {
  margin: 0;
  font-size: var(--font-size-lg);
}

.citizen__body {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
}

.citizen__map {
  flex: 1;
}

.citizen__sheet {
  padding: var(--space-4);
  background: var(--color-surface);
  border-top: 1px solid var(--color-border);
}

.citizen__empty {
  margin: 0;
  color: var(--color-text-muted);
}
</style>
