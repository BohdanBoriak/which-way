<script setup lang="ts">
import { tr } from './locale'
import BackendStatus from './BackendStatus.vue'
import { mockMode } from './mode'
defineEmits<{ retry: [] }>()
</script>

<template>
  <details v-if="mockMode" class="demo-menu">
    <summary>{{ tr('Demo · synthetic') }}</summary>
    <div class="demo-menu__panel">
      <strong>{{ tr('Mock mode · Synthetic test data') }}</strong>
      <slot />
    </div>
  </details>
  <BackendStatus v-else @retry="$emit('retry')" />
</template>

<style scoped>
.demo-menu {
  position: fixed;
  bottom: max(.75rem, env(safe-area-inset-bottom));
  left: max(.75rem, env(safe-area-inset-left));
  z-index: 5;
  color: #eef4f5;
  font-size: .875rem;
}

.demo-menu summary, .demo-menu__panel {
  background: #142027;
  border: 1px solid #40525a;
  border-radius: .65rem;
}

.demo-menu summary { min-height: 44px; width: fit-content; padding: .65rem .75rem; cursor: pointer; color: #ffd597; }
.demo-menu__panel {
  position: absolute;
  bottom: calc(100% + .5rem);
  left: 0;
  display: grid;
  gap: .75rem;
  width: min(22rem, calc(100vw - 2rem));
  max-height: min(67dvh, 30rem);
  overflow-y: auto;
  padding: 1rem;
  box-shadow: 0 .5rem 1.5rem #0006;
}
</style>
