import { fileURLToPath } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'
import { mockServer } from './mock/server.ts'

const apiTarget = process.env.WHICH_WAY_API_TARGET ?? 'http://127.0.0.1:8000'
const dataTarget = process.env.WHICH_WAY_DATA_TARGET ?? apiTarget

export default defineConfig(({ mode }) => ({
  plugins: [vue(), ...(mode === 'mock' ? [mockServer()] : [])],
  server: {
    fs: { allow: [
      fileURLToPath(new URL('./', import.meta.url)),
      fileURLToPath(new URL('../contracts/schemas/', import.meta.url)),
    ] },
    proxy: mode === 'mock' ? undefined : {
      '/api/': { target: apiTarget, changeOrigin: true },
      '/data/': { target: dataTarget, changeOrigin: true },
    },
  },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.spec.ts'],
  },
}))
