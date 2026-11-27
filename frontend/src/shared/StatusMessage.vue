<script setup lang="ts">
defineProps<{ loading?: boolean; error?: string; empty?: string }>()
</script>

<template>
  <p v-if="loading" role="status">Loading…</p>
  <p v-if="error" class="error-message" role="alert">{{ error }}</p>
  <p v-else-if="!loading && empty" role="status">{{ empty }}</p>
</template>
