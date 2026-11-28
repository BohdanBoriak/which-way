<script setup lang="ts">
import { useTemplateRef, useId } from 'vue'
import { tr } from './locale'

defineProps<{ title: string }>()
const dialog = useTemplateRef('dialog')
const heading = useId()
defineExpose({ open: () => dialog.value?.showModal(), close: () => dialog.value?.close() })
</script>

<template>
  <dialog ref="dialog" class="map-dialog" :aria-labelledby="heading">
    <header>
      <h2 :id="heading">{{ title }}</h2>
      <form method="dialog"><button type="submit">{{ tr('Close') }}</button></form>
    </header>
    <slot />
  </dialog>
</template>

<style scoped>
.map-dialog {
  color-scheme: dark;
  width: min(32rem, calc(100% - 1.5rem));
  max-height: calc(100dvh - 2rem);
  overflow: auto;
  padding: 1rem;
  color: #f3f8fc;
  background: #102735;
  border: 1px solid #527082;
  border-radius: 1rem;
}
.map-dialog::backdrop { background: #03101a9c; }
.map-dialog header { display: flex; align-items: center; justify-content: space-between; gap: .7rem; margin-bottom: .75rem; }
.map-dialog h2 { margin: 0; }
.map-dialog button { min-height: 44px; padding: .35rem .7rem; font: inherit; color: inherit; background: #10202e; border: 1px solid #527082; border-radius: .55rem; cursor: pointer; }
.map-dialog :deep(a) { color: #60f7d1; }
</style>
