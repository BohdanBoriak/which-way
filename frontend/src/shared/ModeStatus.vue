<script setup lang="ts">
import BackendStatus from './BackendStatus.vue'
import { mockMode } from './mode'
defineEmits<{ retry: [] }>()
</script>

<template>
  <p v-if="mockMode">Mock mode ? Synthetic test data</p>
  <BackendStatus v-else @retry="$emit('retry')" />
</template>
