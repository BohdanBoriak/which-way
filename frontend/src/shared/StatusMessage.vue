<script setup lang="ts">
import { tr } from './locale'
defineProps<{ loading?: boolean; error?: string; empty?: string }>()
</script>

<template>
  <p v-if="loading" role="status">{{ tr('Loading…') }}</p>
  <p v-if="error" class="error-message" role="alert">{{ tr(error) }}</p>
  <p v-else-if="!loading && empty" role="status">{{ tr(empty) }}</p>
</template>
