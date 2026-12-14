// UI pass screenshots + metrics (manual, not part of CI): dev server on 3109 with the API mocked.
//   cd frontend && $env:UI_PASS_OUT='<folder>'; npx playwright test -c audit/ui-pass.config.mjs
import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  testMatch: 'ui-pass.spec.mjs',
  workers: 1,
  timeout: 120000,
  reporter: 'list',
  use: { baseURL: 'http://127.0.0.1:3109', browserName: 'chromium', serviceWorkers: 'block', permissions: ['geolocation'], geolocation: { latitude: 6.45, longitude: 3.4 } },
  webServer: {
    command: 'npm run dev -- --hostname 127.0.0.1 --port 3109',
    cwd: '..',
    url: 'http://127.0.0.1:3109',
    reuseExistingServer: false,
    timeout: 180000,
    env: {
      NEXT_TELEMETRY_DISABLED: '1',
      NEXT_PUBLIC_SUPABASE_URL: 'https://phase1.supabase.invalid',
      NEXT_PUBLIC_SUPABASE_ANON_KEY: 'synthetic-public-test-key',
      NEXT_PUBLIC_JARVIS_URL: 'https://phase1-api.invalid',
      NEXT_PUBLIC_DICTATION: '1',
      NEXT_PUBLIC_READ_ALOUD: '1',
      NEXT_PUBLIC_DEEP: '1',
      NEXT_PUBLIC_GENUI: '1',
    },
  },
})
