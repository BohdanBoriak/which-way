<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const incidentId = computed(() => {
  const id = route.query.incident_id
  return typeof id === 'string' && /^[A-Za-z0-9_-]+$/.test(id) ? id : ''
})
</script>

<template>
  <main class="citizen-calm calm-main">
    <section class="calm-card" aria-labelledby="simulation-title">
      <p class="demo-label">Mock mode · Simulated emergency alert</p>
      <h1 id="simulation-title">Wildfire near the demonstration area</h1>
      <p>Open the incident to see the next action. This alert is a browser demonstration.</p>
      <RouterLink v-if="incidentId" class="calm-primary"
        :to="{ name: 'citizen', query: { incident_id: incidentId, demo_alert: '1' } }">
        Open Citizen Interface
      </RouterLink>
      <RouterLink v-else :to="{ name: 'operator' }">Open Operator Dashboard to create a demo incident</RouterLink>
    </section>
  </main>
</template>

<style scoped src="./calm.css"></style>
