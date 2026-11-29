<script setup lang="ts">
import { ref } from 'vue'
import type { Position } from '../api/types'
import { tr } from '../shared/locale'
import { parseManualCoordinates } from './browserLocation'

/** Fallback start entry for browsers where the map cannot render (no WebGL) and location is unavailable. */
const emit = defineEmits<{ selected: [coordinates: Position] }>()
const latitude = ref('')
const longitude = ref('')
const error = ref<{ field: 'latitude' | 'longitude'; message: string }>()

function submit() {
  const result = parseManualCoordinates(latitude.value, longitude.value)
  if (!result.ok) {
    error.value = { field: result.field, message: result.message }
    return
  }
  error.value = undefined
  emit('selected', result.position)
}
</script>

<template>
  <form class="manual-coordinates" novalidate @submit.prevent="submit">
    <label>{{ tr('Latitude') }}
      <input v-model="latitude" name="latitude" inputmode="decimal" autocomplete="off" placeholder="50.4501"
        :aria-invalid="error?.field === 'latitude' || undefined" />
    </label>
    <label>{{ tr('Longitude') }}
      <input v-model="longitude" name="longitude" inputmode="decimal" autocomplete="off" placeholder="30.5234"
        :aria-invalid="error?.field === 'longitude' || undefined" />
    </label>
    <button type="submit">{{ tr('Use these coordinates') }}</button>
    <p v-if="error" role="alert" class="manual-coordinates__error">{{ tr(error.message) }}</p>
  </form>
</template>

<style scoped>
.manual-coordinates { display: grid; grid-template-columns: 1fr 1fr; gap: .5rem; }
.manual-coordinates label { display: grid; gap: .25rem; font-size: .85rem; }
.manual-coordinates input {
  min-height: 44px; padding: .4rem .6rem; border-radius: .5rem; border: 1px solid #57727e;
  background: #0f1a20; color: inherit; font: inherit;
}
.manual-coordinates input[aria-invalid] { border-color: #ff8a7a; }
.manual-coordinates button {
  min-height: 44px; padding: .45rem .5rem; color: inherit; font: inherit; background: #102333;
  border: 1px solid #527184; border-radius: .65rem; cursor: pointer;
}
.manual-coordinates button, .manual-coordinates__error { grid-column: 1 / -1; }
.manual-coordinates__error { margin: 0; color: #ffb0a5; font-size: .85rem; }
</style>
