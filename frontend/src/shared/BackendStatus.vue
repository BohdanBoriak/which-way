<script setup lang="ts">
import { tr } from './locale'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { getHealth } from '../api/health'

type Status = 'checking' | 'online' | 'offline'

const status = ref<Status>('checking')
const controller = new AbortController()
const emit = defineEmits<{ retry: [] }>()

const labels: Record<Status, string> = {
  checking: 'Checking backend…',
  online: 'Backend online',
  offline: 'Backend unavailable',
}

async function check() {
  status.value = 'checking'
  try {
    await getHealth(controller.signal)
    if (!controller.signal.aborted) status.value = 'online'
  } catch {
    if (!controller.signal.aborted) status.value = 'offline'
  }
}

function retry() {
  void check()
  emit('retry')
}

onMounted(check)
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <span class="backend-status" :data-status="status">
    <span role="status">
      <span class="backend-status__dot" aria-hidden="true" />
      {{ tr(labels[status]) }}
    </span>
    <button v-if="status === 'offline'" type="button" @click="retry">{{ tr('Retry connection') }}</button>
  </span>
</template>

<style scoped>
.backend-status {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--font-size-sm);
  color: var(--color-text-muted);
  white-space: nowrap;
}

.backend-status__dot {
  width: 0.6rem;
  height: 0.6rem;
  border-radius: 50%;
  background: var(--color-text-muted);
}

[data-status='online'] .backend-status__dot {
  background: var(--color-success);
}

[data-status='offline'] .backend-status__dot {
  background: var(--color-danger);
}
</style>
