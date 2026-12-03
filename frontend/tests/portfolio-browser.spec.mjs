import { test, expect } from '@playwright/test'

// Settings > LivePortfolio, with the API mocked. Hidden when the server answers 404 (flag off); controls are 44px; nothing is changed by the conflict check.
const A = '00000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

async function open(page, { status, onCall = () => {} }) {
  await page.addInitScript(({ key, initial }) => localStorage.setItem(key, JSON.stringify(initial)), { key: authKey, initial: session(A) })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    onCall(req.method(), url.pathname)
    if (url.pathname === '/portfolio/status') return status ? json(status) : json({ detail: 'Not found' }, 404)
    if (url.pathname === '/portfolio/conflicts') return json({ conflicts: [{ topic: 'End date', memory: 'Still at Acme', portfolio: 'Jun 2022 – Nov 2026' }] })
    if (url.pathname === '/portfolio/sync') return json({ status: 'synced', version: 130, chunks: 7 })
    return json({})
  })
  await page.goto('/settings')
}

const connected = { enabled: true, connected: true, last_version: 129, last_synced_at: '2026-12-03T01:00:00+00:00', last_error: null, chunks: 7 }

test.describe('settings: LivePortfolio', () => {
  test('hidden when the server has it switched off', async ({ page }) => {
    await open(page, { status: null })
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'LivePortfolio' })).toHaveCount(0)
  })

  test('connected: shows the version, controls are 44px, the difference check changes nothing', async ({ page }) => {
    const calls = []
    await open(page, { status: connected, onCall: (m, p) => calls.push(`${m} ${p}`) })
    await expect(page.getByRole('heading', { name: 'LivePortfolio' })).toBeVisible()
    await expect(page.getByText(/version 129/)).toBeVisible()
    for (const name of ['Sync now', 'Check for differences', 'Disconnect']) {
      const box = await page.getByRole('button', { name }).boundingBox()
      expect(box.height, name).toBeGreaterThanOrEqual(44)
    }
    await page.getByRole('button', { name: 'Check for differences' }).click()
    await expect(page.getByText('Still at Acme')).toBeVisible()
    await expect(page.getByText(/Nothing was changed/)).toBeVisible()
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE') || c.startsWith('PATCH'))).toEqual([])
  })

  test('not connected: offers Connect and nothing else', async ({ page }) => {
    await open(page, { status: { ...connected, connected: false, last_version: null, last_synced_at: null, chunks: 0 } })
    await expect(page.getByRole('button', { name: 'Connect LivePortfolio' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Disconnect' })).toHaveCount(0)
  })

  test('a failed sync is shown as an alert', async ({ page }) => {
    await open(page, { status: { ...connected, last_error: 'LivePortfolio did not answer in time' } })
    await expect(page.locator('p[role="alert"]')).toContainText('did not answer in time')      // (Next adds its own route-announcer alert)
  })
})
