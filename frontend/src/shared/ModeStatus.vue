<script setup lang="ts">
import BackendStatus from './BackendStatus.vue'
import { mockMode } from './mode'
</script>

<template>
  <strong v-if="mockMode" class="demo-label">Mock mode · Synthetic test data</strong>
  <BackendStatus v-else />
</template>
