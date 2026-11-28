import { ref } from 'vue'
import { ukrainian } from './ukrainian'

function initialLanguage(): 'en' | 'uk' {
  try {
    return localStorage.getItem('which-way.language') === 'uk' ? 'uk' : 'en'
  } catch {
    return 'en'
  }
}

export const language = ref(initialLanguage())
document.documentElement.lang = language.value

export function setLanguage(value: 'en' | 'uk') {
  language.value = value
  document.documentElement.lang = value
  try {
    localStorage.setItem('which-way.language', value)
  } catch {
    // The selected language still applies in this session.
  }
}

export function tr(message: string, values?: Record<string, string | number>) {
  const translation = language.value === 'uk' ? ukrainian.get(message) ?? message : message
  return values ? translation.replace(/\{(\w+)\}/g, (token, key: string) => String(values[key] ?? token)) : translation
}
