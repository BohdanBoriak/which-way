<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import { useRoute } from 'vue-router'
import CitizenHome from './CitizenHome.vue'

const route = useRoute()
const CitizenView = defineAsyncComponent(() => import('./CitizenView.vue'))
</script>

<template>
  <CitizenView v-if="route.query.incident_id !== undefined" />
  <CitizenHome v-else />
</template>
