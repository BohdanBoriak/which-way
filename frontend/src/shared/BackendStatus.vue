<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { getHealth } from '../api/health'

type Status = 'checking' | 'online' | 'offline'

const status = ref<Status>('checking')
const controller = new AbortController()

const labels: Record<Status, string> = {
  checking: 'Checking backend…',
  online: 'Backend online',
  offline: 'Backend unavailable',
}

onMounted(async () => {
  try {
    await getHealth(controller.signal)
    status.value = 'online'
  } catch (error) {
    if (controller.signal.aborted) return
    console.error('Health check failed', error)
    status.value = 'offline'
  }
})

onBeforeUnmount(() => controller.abort())
</script>

<template>
  <span class="backend-status" :data-status="status" role="status">
    <span class="backend-status__dot" aria-hidden="true" />
    {{ labels[status] }}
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
