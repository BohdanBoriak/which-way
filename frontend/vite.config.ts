import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

// Backend URL for the dev server proxy. Override when BACKEND_PORT differs from 8000.
const apiTarget = process.env.WHICH_WAY_API_TARGET ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: {
      // The path is forwarded unchanged: /api/health -> {apiTarget}/api/health.
      '/api': { target: apiTarget, changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.spec.ts'],
  },
})
