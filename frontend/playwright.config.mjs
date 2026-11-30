import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.mjs',
  workers: 1,
  use: {
    baseURL: 'http://127.0.0.1:3107',
    browserName: 'chromium',
    serviceWorkers: 'block',
    permissions: ['geolocation'],
    geolocation: { latitude: 0, longitude: 0 },
  },
  webServer: {
    command: 'npm run dev -- --hostname 127.0.0.1 --port 3107',
    url: 'http://127.0.0.1:3107',
    reuseExistingServer: false,
    timeout: 120000,
    env: {
      NEXT_TELEMETRY_DISABLED: '1',
      NEXT_PUBLIC_SUPABASE_URL: 'https://phase1.supabase.invalid',
      NEXT_PUBLIC_SUPABASE_ANON_KEY: 'synthetic-public-test-key',
      NEXT_PUBLIC_JARVIS_URL: 'https://phase1-api.invalid',
    },
  },
})
