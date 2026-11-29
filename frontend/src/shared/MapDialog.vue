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
    <div class="map-dialog__body"><slot /></div>
  </dialog>
</template>

<style scoped>
.map-dialog {
  --color-text: #f3f8fc;
  --color-text-muted: #bdcfde;
  --color-surface: #0b202d;
  --color-surface-muted: #102735;
  --color-border: #527082;
  --color-accent: #91d7c1;
  --color-danger: #ffb0a9;
  color-scheme: dark;
  width: min(32rem, calc(100% - 1.5rem));
  max-height: calc(100dvh - 2rem);
  overflow: hidden;
  overflow-wrap: anywhere;
  padding: 0;
  color: var(--color-text);
  background: var(--color-surface-muted);
  border: 1px solid var(--color-border);
  border-radius: 1rem;
}
.map-dialog[open] { display: grid; grid-template-rows: auto minmax(0, 1fr); }
.map-dialog::backdrop { background: #03101a9c; }
.map-dialog header { display: flex; align-items: center; justify-content: space-between; gap: .7rem; padding: .65rem .9rem; border-bottom: 1px solid var(--color-border); }
.map-dialog header h2 { margin: 0; font-size: clamp(1.05rem, 3vw, 1.3rem); }
.map-dialog__body { min-width: 0; min-height: 0; overflow: auto; overscroll-behavior: contain; padding: .75rem .9rem 1rem; }
.map-dialog button { min-height: 44px; padding: .35rem .7rem; font: inherit; color: inherit; background: var(--color-surface); border: 1px solid var(--color-border); border-radius: .55rem; cursor: pointer; }
.map-dialog :deep(a) { color: #60f7d1; }
</style>
