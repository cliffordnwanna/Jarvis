import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.spec.mjs',
  workers: 1,
  // CI: print every failure with its test name (the `github` reporter also writes them as annotations, readable without the log), retry once and
  // keep a trace of the failed first attempt. A test that passes on retry is reported as FLAKY (visible), not hidden: fix or quarantine it.
  reporter: process.env.CI ? [['list'], ['github']] : 'list',
  retries: process.env.CI ? 1 : 0,
  use: {
    trace: process.env.CI ? 'on-first-retry' : 'off',
    baseURL: 'http://127.0.0.1:3107',
    browserName: 'chromium',
    serviceWorkers: 'block',
    permissions: ['geolocation', 'microphone'],
    geolocation: { latitude: 0, longitude: 0 },
    // A fake microphone, so the real MediaRecorder path can be tested without hardware.
    launchOptions: { args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'] },
    // Chromium needs a user gesture to start audio; the tests click first, but be explicit for read-aloud playback.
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
      NEXT_PUBLIC_DICTATION: '1',
      NEXT_PUBLIC_READ_ALOUD: '1',
      NEXT_PUBLIC_DEEP: '1',
      NEXT_PUBLIC_GENUI: '1',
    },
  },
})
