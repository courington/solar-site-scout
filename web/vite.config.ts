/// <reference types="vitest/config" />
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// In development the page calls its own origin and Vite passes the API paths to `make dev`'s backend,
// so no CORS is needed locally. A deployed build sets VITE_API_URL to the Modal backend instead.
const BACKEND = 'http://localhost:8000'
const API_PATHS = ['/scout', '/examples', '/cells', '/health']

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: Object.fromEntries(API_PATHS.map((path) => [path, BACKEND])),
  },
  test: {
    include: ['src/**/*.spec.ts'],
  },
})
