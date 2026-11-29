<script setup lang="ts">
import { ref } from 'vue'
import { tr } from '../shared/locale'

defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ open: [id: string] }>()
const id = ref('')
</script>

<template>
  <form class="form-stack open-incident" @submit.prevent="emit('open', id.trim())">
    <label class="field">{{ tr('Open incident by ID') }}
      <input v-model="id" type="text" name="incident_id" autocomplete="off" spellcheck="false" placeholder="incident_…" required />
    </label>
    <div><button type="submit" class="secondary" :disabled="disabled || !id.trim()">{{ tr('Open') }}</button></div>
  </form>
</template>

<style scoped>
.open-incident { margin-top: 1rem; }
</style>
