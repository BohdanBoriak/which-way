<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import { useRoute } from 'vue-router'
import CitizenHome from './CitizenHome.vue'

defineProps<{ demonstration?: boolean }>()
const route = useRoute()
const CitizenView = defineAsyncComponent(() => import('./CitizenView.vue'))
</script>

<template>
  <CitizenView v-if="demonstration || route.query.incident_id !== undefined"
    :key="demonstration ? 'demo' : 'incident'" :demonstration="demonstration" />
  <CitizenHome v-else />
</template>
