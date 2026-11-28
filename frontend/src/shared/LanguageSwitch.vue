<script setup lang="ts">
import { language, setLanguage, tr } from './locale'

function changeLanguage(event: Event) {
  const select = event.currentTarget as HTMLSelectElement
  setLanguage(select.value === 'uk' ? 'uk' : 'en')
}
</script>

<template>
  <label class="language-switch">
    <span>{{ tr('Language') }}</span>
    <select :value="language" @change="changeLanguage">
      <option value="en" lang="en" aria-label="English">EN</option>
      <option value="uk" lang="uk" aria-label="Українська">UA</option>
    </select>
  </label>
</template>

<style scoped>
.language-switch {
  position: relative;
  flex: none;
}
.language-switch span {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
.language-switch select {
  width: auto;
  min-height: 44px;
  padding: .35rem .45rem;
  border: 1px solid #526a75;
  border-radius: .6rem;
  color: #f2f7f7;
  background: #142027;
  color-scheme: dark;
  font: inherit;
}
</style>
