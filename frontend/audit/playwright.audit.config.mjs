// Frontend audit (manual, not part of CI): builds the production app and serves it, with the API mocked, then measures every screen.
//   cd frontend && npx playwright test -c audit/playwright.audit.config.mjs
// Results land in audit/results/ (ignored by git); the findings are summarised in docs/FRONTEND_AUDIT.md.
import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: '.',
  testMatch: 'audit.spec.mjs',
  workers: 1,
  timeout: 240000,
  reporter: 'list',
  use: { baseURL: 'http://127.0.0.1:3108', browserName: 'chromium', serviceWorkers: 'allow', permissions: ['geolocation', 'microphone'], geolocation: { latitude: 0, longitude: 0 } },
  webServer: {
    // A PRODUCTION build: `next dev` is much slower and would make every number wrong.
    command: 'npm run build && npx next start -p 3108 -H 127.0.0.1',
    cwd: '..',
    url: 'http://127.0.0.1:3108',
    reuseExistingServer: false,
    timeout: 360000,
    env: {
      NEXT_TELEMETRY_DISABLED: '1',
      NEXT_PUBLIC_SUPABASE_URL: 'https://phase1.supabase.invalid',
      NEXT_PUBLIC_SUPABASE_ANON_KEY: 'synthetic-public-test-key',
      NEXT_PUBLIC_JARVIS_URL: 'https://phase1-api.invalid',
      NEXT_PUBLIC_DICTATION: '1',
      NEXT_PUBLIC_READ_ALOUD: '1',
      NEXT_PUBLIC_VOICE_PTT: '1',
    },
  },
})
