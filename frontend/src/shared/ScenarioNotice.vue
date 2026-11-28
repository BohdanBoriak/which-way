<script setup lang="ts">
import { ref, watch } from 'vue'

const props = defineProps<{ noticeKey?: string; message: string }>()
const visible = ref(false)
let lastNotice: string | undefined

watch(() => props.noticeKey, (key, _, onCleanup) => {
  visible.value = Boolean(key && key !== lastNotice)
  if (!key || !visible.value) return
  lastNotice = key
  const timer = window.setTimeout(() => { visible.value = false }, 5000)
  onCleanup(() => window.clearTimeout(timer))
}, { immediate: true })
</script>

<template>
  <div class="scenario-notice" role="status">
    <p v-if="visible"><span aria-hidden="true">⚠</span> {{ message }}</p>
  </div>
</template>

<style scoped>
.scenario-notice {
  position: absolute;
  z-index: 3;
  inset: 3.8rem .8rem auto;
  display: grid;
  justify-items: center;
  pointer-events: none;
}
.scenario-notice p {
  display: flex;
  align-items: center;
  gap: .7rem;
  width: fit-content;
  max-width: 100%;
  margin: 0;
  padding: .65rem .95rem;
  color: #fff7f6;
  background: linear-gradient(150deg, #bb302e, #891d24);
  border: 1px solid #ff7c6c;
  border-radius: .8rem;
  box-shadow: 0 .4rem 1.6rem #0009;
  font-weight: 750;
}
</style>
