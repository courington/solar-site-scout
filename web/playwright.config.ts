// End-to-end tests (SPEC.md, Testing Strategy): the production build, served by `vite preview`, in headless
// Chromium. The backend is never called: each test answers /examples and /scout itself (e2e/scout.spec.ts).
// The build has no Mapbox token, so the map shows its "unavailable" note, as it does in CI.

import { defineConfig, devices } from '@playwright/test'

const PORT = 4173
const CI = Boolean(process.env.CI)

export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  forbidOnly: CI,
  retries: CI ? 1 : 0,
  reporter: CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: `npx vite build && npx vite preview --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}`,
    reuseExistingServer: false,
    timeout: 120_000,
    // Variables already set win over .env files, so a token in web/.env.local can't reach this build.
    env: { VITE_API_URL: '', VITE_MAPBOX_TOKEN: '', VITE_LOGFIRE_URL: '' },
  },
})
