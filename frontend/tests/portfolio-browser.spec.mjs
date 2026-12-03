import { test, expect } from '@playwright/test'

// Settings: four quiet groups (Name, Connections, Dictation, Location), with the API mocked. A row is hidden only when the server says the feature is
// not offered (404); every control is 44px; nothing is changed by the difference check.
const A = '00000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

const profileSaved = []
async function open(page, { status, connections, portfolioFails = false, profileName = 'Clifford', accuracy, source = 'gps', onCall = () => {} }) {
  await page.addInitScript(({ key, initial }) => localStorage.setItem(key, JSON.stringify(initial)), { key: authKey, initial: session(A) })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    onCall(req.method(), url.pathname)
    if (url.pathname === '/context/latest') return json({ location: { area: 'Lekki', city: 'Lagos', country: 'Nigeria' }, _meta: { fix_source: source, fix_time_ms: Date.now() - 7 * 60000, ...(accuracy !== undefined ? { fix_accuracy_m: accuracy } : {}) } })
    if (url.pathname === '/users/profile' && req.method() === 'PATCH') { profileSaved.push(req.postDataJSON()); return json({ status: 'updated' }) }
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
const google = (services) => ({ google: { configured: true }, services })
const svc = (provider, label, status = 'not_connected', account_email = null) => ({ provider, label, can: 'x', status, account_email, last_error: null })

test.describe('settings', () => {
  test('hidden rows: no LivePortfolio and no Connections when the server offers neither', async ({ page }) => {
    await open(page, { status: null })
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Connections' })).toHaveCount(0)
    await expect(page.getByText('LivePortfolio', { exact: true })).toHaveCount(0)
  })

  test('four groups, no helper paragraphs except the one under Connections', async ({ page }) => {
    await open(page, { status: connected, connections: google([svc('google_gmail', 'Gmail', 'connected', 'me@gmail.com')]) })
    for (const name of ['Name', 'Connections', 'Dictation', 'Location']) await expect(page.getByRole('heading', { name, level: 2 })).toBeVisible()
    await expect(page.getByText('Personal Google accounts only')).toBeVisible()
    await expect(page.getByText(/Coming in Phase 2/)).toHaveCount(0)
    await expect(page.getByRole('link', { name: /Back to chat/ })).toHaveAttribute('href', '/')
  })

  test('connections: one row per service with a status dot, the account in small text and one button', async ({ page }) => {
    const calls = []
    const services = [svc('google_gmail', 'Gmail', 'connected', 'me@gmail.com'), svc('google_calendar', 'Calendar'), { ...svc('google_drive', 'Drive', 'needs_reconnect'), last_error: 'revoked' }]
    await open(page, { status: connected, connections: google(services), onCall: (m, p) => calls.push(`${m} ${p}`) })
    await expect(page.getByText('me@gmail.com')).toBeVisible()
    await expect(page.getByText('Needs to be reconnected').first()).toBeVisible()
    await expect(page.getByRole('img', { name: 'Connected', exact: true })).toHaveCount(2)                 // Gmail and LivePortfolio
    for (const name of ['Disconnect Gmail', 'Connect Calendar', 'Reconnect Drive', 'Sync LivePortfolio', 'Disconnect LivePortfolio']) {
      const box = await page.getByRole('button', { name, exact: true }).boundingBox()
      expect(box.height, name).toBeGreaterThanOrEqual(44)
      expect(box.width, name).toBeGreaterThanOrEqual(44)
    }
    await expect(page.getByText(/Version 129/)).toBeVisible()
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE'))).toEqual([])    // looking changes nothing
  })

  test('LivePortfolio not connected offers only Connect', async ({ page }) => {
    await open(page, { status: { ...connected, connected: false, last_version: null, last_synced_at: null, chunks: 0 } })
    await expect(page.getByRole('button', { name: 'Connect LivePortfolio' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Disconnect LivePortfolio' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Sync LivePortfolio' })).toHaveCount(0)
  })

  test('a failing status call is shown with a Retry, never hidden', async ({ page }) => {
    await open(page, { status: null, portfolioFails: true, connections: 'fail' })
    await expect(page.getByText("LivePortfolio: couldn't check.")).toBeVisible()
    await expect(page.getByText("Google connections: couldn't check.")).toBeVisible()
    await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(2)
  })

  test('a failed sync says "Sync failed, tap to retry" and nothing technical', async ({ page }) => {
    await open(page, { status: { ...connected, last_error: 'ImportError: No module named mcp' } })
    await expect(page.getByText('Sync failed, tap to retry')).toBeVisible()
    await expect(page.getByText(/ImportError|No module/)).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Sync LivePortfolio' })).toHaveText('Retry')
  })

  test('the difference check lives under Advanced and changes nothing', async ({ page }) => {
    const calls = []
    await open(page, { status: connected, onCall: (m, p) => calls.push(`${m} ${p}`) })
    await expect(page.getByRole('button', { name: 'Check for differences' })).toBeHidden()      // not in the main view
    await page.getByText('Advanced').click()
    const check = page.getByRole('button', { name: 'Check for differences' })
    expect((await check.boundingBox()).height).toBeGreaterThanOrEqual(44)
    await check.click()
    await expect(page.getByText('Still at Acme')).toBeVisible()
    await expect(page.getByText(/Nothing was changed/)).toBeVisible()
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE') || c.startsWith('PATCH'))).toEqual([])
  })

  test('connections are hidden while the server has no Google credentials', async ({ page }) => {
    await open(page, { status: null, connections: { google: { configured: false }, services: [] } })
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Connections' })).toHaveCount(0)
  })

  test('location is one line: place, how long ago, accuracy', async ({ page }) => {
    await open(page, { status: null, accuracy: 18 })
    await expect(page.getByText('Lekki, Lagos, Nigeria · updated 7 min ago · ±18 m')).toBeVisible()
  })

  test('a fix worse than 500 m is shown as approximate, with no neighbourhood', async ({ page }) => {
    await open(page, { status: null, accuracy: 4200 })
    const line = page.getByText(/Lagos, Nigeria · updated 7 min ago · ±4\.2 km · approximate/)
    await expect(line).toBeVisible()
    await expect(page.getByText(/Lekki/)).toHaveCount(0)
  })

  test('a default place is never presented as the user position', async ({ page }) => {
    await open(page, { status: null, source: 'default' })
    await expect(page.getByText(/a default place, not your position/)).toBeVisible()
    await expect(page.getByText(/Lekki/)).toHaveCount(0)
  })

  test('Settings scrolls: the last section is reachable on a 360x640 phone and on a desktop', async ({ browser }) => {
    for (const viewport of [{ width: 360, height: 640 }, { width: 1280, height: 720 }]) {
      const context = await browser.newContext({ viewport })
      const page = await context.newPage()
      const services = [svc('google_gmail', 'Gmail'), svc('google_calendar', 'Calendar'), svc('google_drive', 'Drive')]
      await open(page, { status: connected, connections: google(services), accuracy: 20 })
      const box = page.getByTestId('settings-scroll')
      await expect(page.getByRole('heading', { name: 'Location', level: 2 })).toBeAttached()
      if (viewport.width < 500) expect(await box.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true)     // it really needs to scroll here
      await page.getByText('Advanced').scrollIntoViewIfNeeded()
      await page.getByText('Advanced').click()
      await page.getByRole('button', { name: 'Check for differences' }).click()                                       // clickable at the bottom of the page
      await expect(page.getByText(/Nothing was changed/)).toBeVisible()
      await context.close()
    }
  })

  test('Name: one field, saves on blur with no Save button, and sends only display_name', async ({ page }) => {
    profileSaved.length = 0
    await open(page, { status: { ...connected, suggested_name: 'Clifford N.' }, profileName: 'Clifford' })
    const field = page.getByLabel('What JARVIS should call you')
    await expect(field).toHaveValue('Clifford')
    await expect(page.getByRole('button', { name: 'Save' })).toHaveCount(0)
    expect((await field.boundingBox()).height).toBeGreaterThanOrEqual(44)
    await field.fill('Cliff')
    await field.blur()
    await expect(page.getByText(/JARVIS will call you Cliff\./)).toBeVisible()
    expect(profileSaved).toEqual([{ display_name: 'Cliff' }])
    await field.fill('Cliff')                                                                 // unchanged: no second save
    await field.blur()
    expect(profileSaved).toHaveLength(1)
  })

  test('the portfolio name is offered, never applied for you', async ({ page }) => {
    profileSaved.length = 0
    await open(page, { status: { ...connected, suggested_name: 'Clifford N.' }, profileName: 'Clifford' })
    expect(profileSaved).toEqual([])
    await page.getByRole('button', { name: /Use .Clifford N\.. from LivePortfolio/ }).click()
    await expect(page.getByLabel('What JARVIS should call you')).toHaveValue('Clifford N.')
    await expect.poll(() => profileSaved.length).toBe(1)
    expect(profileSaved[0]).toEqual({ display_name: 'Clifford N.' })
  })

  test('Dictation: one toggle row, remembered after a reload', async ({ page }) => {
    await open(page, { status: null })
    const box = page.getByLabel('Send dictated messages immediately')
    await expect(box).not.toBeChecked()
    expect((await page.locator('label', { hasText: 'Send dictated messages immediately' }).boundingBox()).height).toBeGreaterThanOrEqual(44)
    await box.check()
    expect(await page.evaluate(() => localStorage.getItem('jarvis_dictation_send'))).toBe('1')
    await page.reload()
    await expect(page.getByLabel('Send dictated messages immediately')).toBeChecked()
  })
})
