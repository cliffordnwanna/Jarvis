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

const profileSaved = []
async function open(page, { status, connections, portfolioFails = false, profileName = 'Clifford', onCall = () => {} }) {
  await page.addInitScript(({ key, initial }) => localStorage.setItem(key, JSON.stringify(initial)), { key: authKey, initial: session(A) })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    onCall(req.method(), url.pathname)
    if (url.pathname === '/context/latest') return json({ location: { area: 'Lekki', city: 'Lagos', country: 'Nigeria' }, _meta: { fix_source: 'gps', fix_time_ms: Date.now() - 7 * 60000 } })
    if (url.pathname === '/users/profile' && req.method() === 'PATCH') { onCall('PATCH', '/users/profile'); profileSaved.push(req.postDataJSON()); return json({ status: 'updated' }) }
    if (url.pathname === '/users/profile') return json({ timezone: 'Africa/Lagos', display_name: profileName })
    if (url.pathname === '/connections') return connections === 'fail' ? json({ detail: 'boom' }, 500) : connections ? json(connections) : json({ detail: 'Not found' }, 404)
    if (url.pathname === '/portfolio/status' && portfolioFails) return json({ detail: 'boom' }, 500)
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

  test('a failing status call is shown with a Retry, never hidden', async ({ page }) => {
    await open(page, { status: null, portfolioFails: true, connections: 'fail' })
    await expect(page.getByText("LivePortfolio: couldn't check status.")).toBeVisible()
    await expect(page.getByText("Connections: couldn't check status.")).toBeVisible()
    await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(2)
  })

  test('connections: one row per Google service, 44px buttons, connect/disconnect/reconnect states', async ({ page }) => {
    const calls = []
    const services = [
      { provider: 'google_gmail', label: 'Gmail', can: 'search and read your email', status: 'connected', account_email: 'me@gmail.com', last_error: null },
      { provider: 'google_calendar', label: 'Google Calendar', can: 'read your events', status: 'not_connected', account_email: null, last_error: null },
      { provider: 'google_drive', label: 'Google Drive', can: 'read your files', status: 'needs_reconnect', account_email: null, last_error: 'revoked' },
    ]
    await open(page, { status: null, connections: { google: { configured: true }, services }, onCall: (m, p) => calls.push(`${m} ${p}`) })
    await expect(page.getByRole('heading', { name: 'Connections' })).toBeVisible()
    await expect(page.getByText('Connected as me@gmail.com')).toBeVisible()
    await expect(page.getByText('Needs to be reconnected')).toBeVisible()
    for (const name of ['Disconnect Gmail', 'Connect Google Calendar', 'Reconnect Google Drive']) {
      const box = await page.getByRole('button', { name }).boundingBox()
      expect(box.height, name).toBeGreaterThanOrEqual(44)
    }
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE'))).toEqual([])
  })

  test('connections are hidden while the server has no Google credentials', async ({ page }) => {
    await open(page, { status: null, connections: { google: { configured: false }, services: [] } })
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Connections' })).toHaveCount(0)
  })

  test('location and time shows the place, the fix age and the time zone; the Phase 2 stub is gone', async ({ page }) => {
    await open(page, { status: null })
    await expect(page.getByRole('heading', { name: 'Location and time' })).toBeVisible()
    await expect(page.getByText(/Lekki, Lagos, Nigeria · fix 7 min ago/)).toBeVisible()
    await expect(page.getByText('Source: browser GPS')).toBeVisible()
    await expect(page.getByText('Time zone: Africa/Lagos')).toBeVisible()
    await expect(page.getByText(/Coming in Phase 2/)).toHaveCount(0)
    await expect(page.getByRole('link', { name: /Back to chat/ })).toHaveAttribute('href', '/')
  })

  test('Settings scrolls: the last section is reachable on a 360x640 phone and on a desktop', async ({ browser }) => {
    for (const viewport of [{ width: 360, height: 640 }, { width: 1280, height: 720 }]) {
      const context = await browser.newContext({ viewport })
      const page = await context.newPage()
      const services = ['google_gmail', 'google_calendar', 'google_drive'].map((p) => ({ provider: p, label: p, can: 'x', status: 'not_connected', account_email: null, last_error: null }))
      await open(page, { status: connected, connections: { google: { configured: true }, services } })
      const box = page.getByTestId('settings-scroll')
      await expect(page.getByRole('heading', { name: 'LivePortfolio' })).toBeAttached()
      if (viewport.width < 500) expect(await box.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)     // it really needs to scroll here
      await page.getByRole('button', { name: 'Disconnect', exact: true }).last().scrollIntoViewIfNeeded()
      await page.getByRole('button', { name: 'Check for differences' }).click()                                      // clickable at the bottom of the page
      await expect(page.getByText(/Nothing was changed/)).toBeVisible()
      await context.close()
    }
  })

  test('Profile: the name field shows the stored name and Save sends only display_name', async ({ page }) => {
    profileSaved.length = 0
    await open(page, { status: { ...connected, suggested_name: 'Clifford N.' }, profileName: 'Clifford' })
    const field = page.getByLabel('What JARVIS should call you')
    await expect(field).toHaveValue('Clifford')
    await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled()                       // nothing changed yet
    await page.getByRole('button', { name: /Use .Clifford N\.. from your portfolio/ }).click()   // a suggestion is offered, never applied for you
    await expect(field).toHaveValue('Clifford N.')
    await page.getByRole('button', { name: 'Save' }).click()
    await expect(page.getByText(/JARVIS will call you Clifford N\./)).toBeVisible()
    expect(profileSaved).toEqual([{ display_name: 'Clifford N.' }])
  })

  test('Voice and dictation: the preference moved here from the chat and is remembered', async ({ page }) => {
    await open(page, { status: null })
    const box = page.getByLabel('Send dictated messages immediately')
    await expect(box).not.toBeChecked()
    await box.check()
    expect(await page.evaluate(() => localStorage.getItem('jarvis_dictation_send'))).toBe('1')
    await page.reload()
    await expect(page.getByLabel('Send dictated messages immediately')).toBeChecked()
  })

  test('a failed sync is shown as an alert', async ({ page }) => {
    await open(page, { status: { ...connected, last_error: 'LivePortfolio did not answer in time' } })
    await expect(page.locator('p[role="alert"]')).toContainText('did not answer in time')      // (Next adds its own route-announcer alert)
  })
})
