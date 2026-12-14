import { test, expect } from '@playwright/test'

// Settings (UI pass D): five sections (Profile, Connections, Notifications, Voice & dictation, About), with the API mocked. A feature is hidden
// only when the server says it is not offered (404); every control is 44px; nothing is changed by looking or by the difference check.
// Desktop (the default 1280x720 viewport) shows the section list beside a pane; the phone tests at the end cover the list -> screen flow.
const A = '00000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

const profileSaved = []
async function open(page, { status, connections, portfolioFails = false, profileName = 'Clifford', accuracy, source = 'gps', onCall = () => {}, path = '/settings', logout = 'ok' }) {
  await page.addInitScript(({ key, initial }) => { if (!sessionStorage.getItem('signed-out')) localStorage.setItem(key, JSON.stringify(initial)) }, { key: authKey, initial: session(A) })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin === 'https://phase1.supabase.invalid' && url.pathname === '/auth/v1/logout') {
      onCall(req.method(), url.pathname)
      return logout === 'ok' ? route.fulfill({ status: 204, headers: { 'access-control-allow-origin': '*' } }) : route.abort()
    }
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
  await page.goto(path)
}

const connected = { enabled: true, connected: true, last_version: 129, last_synced_at: '2026-12-03T01:00:00+00:00', last_error: null, chunks: 7 }
const google = (services) => ({ google: { configured: true }, services })
const svc = (provider, label, status = 'not_connected', account_email = null) => ({ provider, label, can: 'x', status, account_email, last_error: null })
const sections = (page) => page.getByRole('navigation', { name: 'Settings sections' })

async function size(locator, name) {
  const box = await locator.boundingBox()
  expect(box.height, name).toBeGreaterThanOrEqual(44)
  expect(box.width, name).toBeGreaterThanOrEqual(44)
}

test.describe('settings', () => {
  test('hidden: no Connections section and no LivePortfolio when the server offers neither', async ({ page }) => {
    await open(page, { status: null })
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(sections(page).getByRole('link', { name: 'Profile' })).toBeVisible()
    await expect(sections(page).getByRole('link', { name: 'Connections' })).toHaveCount(0)
    await expect(page.getByText('LivePortfolio', { exact: true })).toHaveCount(0)
  })

  test('five sections; /settings opens Profile beside the list; Back to chat; no placeholder text', async ({ page }) => {
    await open(page, { status: connected, connections: google([svc('google_gmail', 'Gmail', 'connected', 'me@gmail.com')]) })
    await expect(sections(page).getByRole('link')).toHaveText(['Profile', 'Connections', 'Notifications', 'Voice & dictation', 'About'])
    await expect(sections(page).getByRole('link', { name: 'Profile' })).toHaveAttribute('aria-current', 'page')
    for (const name of ['Name', 'Location']) await expect(page.getByRole('heading', { name, level: 3 })).toBeVisible()
    await expect(page.getByText(/Coming in Phase 2/)).toHaveCount(0)
    await expect(page.getByRole('link', { name: /Back to chat/ })).toHaveAttribute('href', '/')
    await sections(page).getByRole('link', { name: 'Connections' }).click()
    await expect(page).toHaveURL(/\/settings\/connections$/)
    await expect(page.getByText('Personal Google accounts only.')).toBeVisible()
    const pane = (await page.getByTestId('settings-scroll').boundingBox()).width
    expect(pane).toBeGreaterThan(600)
  })

  test('Drive v2: a connected Drive missing the create permission offers one Reconnect; without the flag there is no row', async ({ page }) => {
    const calls = []
    const drive = { ...svc('google_drive', 'Drive', 'connected', 'me@gmail.com'), upgrade: 'Reconnect to allow creating files' }
    await open(page, { status: null, connections: google([drive]), onCall: (m, p) => calls.push(`${m} ${p}`), path: '/settings/connections/google_drive' })
    await expect(page.getByText('Reconnect to allow creating files')).toBeVisible()
    await expect(page.getByText('Adds permission for files JARVIS creates only')).toBeVisible()
    const button = page.getByRole('button', { name: 'Reconnect Drive to allow creating files', exact: true })
    await size(button, 'Reconnect Drive to allow creating files')
    await size(page.getByRole('button', { name: 'Disconnect Drive', exact: true }), 'Disconnect Drive')
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE'))).toEqual([])
    await button.click()
    await expect.poll(() => calls).toContain('POST /connections/google_drive/connect')

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await open(page, { status: null, connections: google([{ ...drive, upgrade: null }]), path: '/settings/connections/google_drive' })
    await expect(page.getByText('me@gmail.com')).toBeVisible()
    await expect(page.getByText('Reconnect to allow creating files')).toHaveCount(0)
  })

  test('Notion: a row only when the server offers it; its screen connects, shows the workspace and disconnects', async ({ page }) => {
    const calls = []
    const base = google([svc('google_gmail', 'Gmail', 'connected', 'me@gmail.com')])
    await open(page, { status: null, connections: base, path: '/settings/connections' })
    await expect(page.getByText('Gmail', { exact: true })).toBeVisible()
    await expect(page.getByRole('link', { name: /\bNotion\b/ })).toHaveCount(0)

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    const notion = (status, workspace = null) => ({ ...base, notion: { provider: 'notion', label: 'Notion', status, workspace } })
    await open(page, { status: null, connections: notion('not_connected'), onCall: (m, p) => calls.push(`${m} ${p}`), path: '/settings/connections' })
    await page.getByTestId('settings-scroll').getByRole('link', { name: /\bNotion\b/ }).click()
    await expect(page).toHaveURL(/\/settings\/connections\/notion$/)
    const connect = page.getByRole('button', { name: 'Connect Notion', exact: true })
    await size(connect, 'Connect Notion')
    await expect(page.getByText(/JARVIS asks before it saves or changes a note/)).toBeVisible()
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE'))).toEqual([])
    await connect.click()
    await expect.poll(() => calls).toContain('POST /connections/notion/connect')

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    const later = []
    await open(page, { status: null, connections: notion('connected', 'Personal space'), onCall: (m, p) => later.push(`${m} ${p}`), path: '/settings/connections/notion' })
    await expect(page.getByText('Personal space')).toBeVisible()
    await size(page.getByRole('button', { name: 'Disconnect Notion', exact: true }), 'Disconnect Notion')
    await page.getByRole('button', { name: 'Disconnect Notion', exact: true }).click()
    await expect.poll(() => later).toContain('DELETE /connections/notion')

    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await open(page, { status: null, connections: notion('needs_reconnect'), path: '/settings/connections/notion' })
    await size(page.getByRole('button', { name: 'Reconnect Notion', exact: true }), 'Reconnect Notion')
  })

  test('connections: one row per service with a status dot and the account; each opens its own screen with one action', async ({ page }) => {
    const calls = []
    const services = [svc('google_gmail', 'Gmail', 'connected', 'me@gmail.com'), svc('google_calendar', 'Calendar'), { ...svc('google_drive', 'Drive', 'needs_reconnect'), last_error: 'revoked' }]
    await open(page, { status: connected, connections: google(services), onCall: (m, p) => calls.push(`${m} ${p}`), path: '/settings/connections' })
    await expect(page.getByText('me@gmail.com')).toBeVisible()
    await expect(page.getByText('Reconnect needed').first()).toBeVisible()
    await expect(page.getByRole('img', { name: 'Connected', exact: true })).toHaveCount(2)                 // Gmail and LivePortfolio
    await expect(page.getByText(/Version 129/)).toBeVisible()
    for (const [row, action] of [['Gmail', 'Disconnect Gmail'], ['Calendar', 'Connect Calendar'], ['Drive', 'Reconnect Drive'], ['LivePortfolio', 'Sync LivePortfolio']]) {
      await page.getByTestId('settings-scroll').getByRole('link', { name: new RegExp(`\\b${row}\\b`) }).click()     // "Connected Gmail me@gmail.com"
      await size(page.getByRole('button', { name: action, exact: true }), action)
      await page.getByRole('link', { name: 'Connections', exact: true }).last().click()
    }
    await page.goto('/settings/connections/portfolio')
    await size(page.getByRole('button', { name: 'Disconnect LivePortfolio', exact: true }), 'Disconnect LivePortfolio')
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE'))).toEqual([])    // looking changes nothing
  })

  test('LivePortfolio not connected offers only Connect', async ({ page }) => {
    await open(page, { status: { ...connected, connected: false, last_version: null, last_synced_at: null, chunks: 0 }, path: '/settings/connections/portfolio' })
    await expect(page.getByRole('button', { name: 'Connect LivePortfolio' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Disconnect LivePortfolio' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Sync LivePortfolio' })).toHaveCount(0)
  })

  test('a failing status call is shown with a Retry, never hidden', async ({ page }) => {
    await open(page, { status: null, portfolioFails: true, connections: 'fail', path: '/settings/connections' })
    await expect(page.getByText("LivePortfolio: couldn't check.")).toBeVisible()
    await expect(page.getByText("Google connections: couldn't check.")).toBeVisible()
    await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(2)
  })

  test('a failed sync says "Sync failed, tap to retry" and nothing technical', async ({ page }) => {
    await open(page, { status: { ...connected, last_error: 'ImportError: No module named mcp' }, path: '/settings/connections' })
    await expect(page.getByText('Sync failed, tap to retry')).toBeVisible()
    await expect(page.getByText(/ImportError|No module/)).toHaveCount(0)
    await page.goto('/settings/connections/portfolio')
    await expect(page.getByRole('button', { name: 'Sync LivePortfolio' })).toHaveText('Retry')
    await expect(page.getByText(/ImportError|No module/)).toHaveCount(0)
  })

  test('the difference check lives on the LivePortfolio screen and changes nothing', async ({ page }) => {
    const calls = []
    await open(page, { status: connected, onCall: (m, p) => calls.push(`${m} ${p}`), path: '/settings/connections' })
    await expect(page.getByRole('button', { name: 'Check for differences' })).toHaveCount(0)      // not in the list
    await page.goto('/settings/connections/portfolio')
    const check = page.getByRole('button', { name: 'Check for differences' })
    expect((await check.boundingBox()).height).toBeGreaterThanOrEqual(44)
    await check.click()
    await expect(page.getByText('Still at Acme')).toBeVisible()
    await expect(page.getByText(/Nothing was changed/).first()).toBeVisible()
    expect(calls.filter((c) => c.startsWith('POST') || c.startsWith('DELETE') || c.startsWith('PATCH'))).toEqual([])
  })

  test('connections are hidden while the server has no Google credentials', async ({ page }) => {
    await open(page, { status: null, connections: { google: { configured: false }, services: [] } })
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect(sections(page).getByRole('link', { name: 'Connections' })).toHaveCount(0)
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

  test('a section scrolls inside its pane and its last control is reachable, on a 360x640 phone and on a desktop', async ({ browser }) => {
    for (const viewport of [{ width: 360, height: 640 }, { width: 1280, height: 720 }]) {
      const context = await browser.newContext({ viewport })
      const page = await context.newPage()
      await open(page, { status: connected, accuracy: 20, path: '/settings/connections/portfolio' })
      const pane = page.getByTestId('settings-scroll')
      expect(await pane.evaluate((el) => getComputedStyle(el).overflowY)).toBe('auto')
      await page.getByRole('button', { name: 'Check for differences' }).click()
      await expect(page.getByText(/Nothing was changed/).first()).toBeVisible()
      await page.getByRole('button', { name: 'Disconnect LivePortfolio' }).scrollIntoViewIfNeeded()
      await expect(page.getByRole('button', { name: 'Disconnect LivePortfolio' })).toBeInViewport()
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

  test('Dictation: one switch row, remembered after a reload', async ({ page }) => {
    await open(page, { status: null, path: '/settings/voice' })
    const sw = page.getByRole('switch', { name: 'Send dictated messages immediately' })
    await expect(sw).not.toBeChecked()
    expect((await sw.boundingBox()).height).toBeGreaterThanOrEqual(44)
    await sw.click()
    await expect(sw).toBeChecked()
    expect(await page.evaluate(() => localStorage.getItem('jarvis_dictation_send'))).toBe('1')
    await page.reload()
    await expect(page.getByRole('switch', { name: 'Send dictated messages immediately' })).toBeChecked()
  })

  test('Notifications shows quiet hours, the daily limit and when the briefing arrives, all read-only', async ({ page }) => {
    await open(page, { status: null, path: '/settings/notifications' })
    for (const text of ['22:00 – 06:30', '8 messages a day', 'Arrives at 06:30, when quiet hours end']) await expect(page.getByText(text)).toBeVisible()
    await expect(page.getByTestId('settings-scroll').getByRole('textbox')).toHaveCount(0)
  })

  test('About shows the version, and Sign out ends the session and goes to /login', async ({ page }) => {
    const calls = []
    await open(page, { status: null, path: '/settings/about', onCall: (m, p) => calls.push(`${m} ${p}`) })
    await expect(page.getByText('development build')).toBeVisible()
    const out = page.getByRole('button', { name: 'Sign out' })
    await size(out, 'Sign out')
    await page.evaluate(() => sessionStorage.setItem('signed-out', '1'))
    await out.click()
    await expect(page).toHaveURL(/\/login$/)
    expect(calls).toContain('POST /auth/v1/logout')
    expect(await page.evaluate(() => Object.keys(localStorage).filter(k => /^sb-.+-auth-token$/.test(k)))).toEqual([])
  })

  test('Sign out still signs out on this device when the server cannot be reached', async ({ page }) => {
    await open(page, { status: null, path: '/settings/about', logout: 'unreachable' })
    await page.evaluate(() => sessionStorage.setItem('signed-out', '1'))
    await page.getByRole('button', { name: 'Sign out' }).click()
    await expect(page).toHaveURL(/\/login$/)
    expect(await page.evaluate(() => Object.keys(localStorage).filter(k => /^sb-.+-auth-token$/.test(k)))).toEqual([])
  })
})

test.describe('settings on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('/settings is the list; a section is its own screen with a back button; a deep link to a connection works', async ({ page }) => {
    const services = [svc('google_gmail', 'Gmail', 'connected', 'me@gmail.com')]
    await open(page, { status: connected, connections: google(services) })
    await expect(page.getByTestId('settings-scroll')).toBeHidden()                            // no pane on the list screen
    for (const name of ['Profile', 'Connections', 'Notifications', 'Voice & dictation', 'About']) {
      await size(sections(page).getByRole('link', { name }), name)
    }
    await sections(page).getByRole('link', { name: 'Notifications' }).click()
    await expect(page).toHaveURL(/\/settings\/notifications$/)
    await expect(sections(page)).toBeHidden()
    await expect(page.getByText('8 messages a day')).toBeVisible()
    await page.getByRole('link', { name: 'Back to Settings' }).click()
    await expect(page).toHaveURL(/\/settings$/)
    await page.goto('/settings/connections/google_gmail')
    await expect(page.getByRole('button', { name: 'Disconnect Gmail' })).toBeVisible()
    await page.getByRole('link', { name: 'Back to Connections' }).click()
    await expect(page).toHaveURL(/\/settings\/connections$/)
    await expect(page.getByText('me@gmail.com')).toBeVisible()
  })

  test('an unknown settings address shows the list, never a blank screen', async ({ page }) => {
    await open(page, { status: null, path: '/settings/nope/really' })
    await expect(sections(page).getByRole('link', { name: 'Profile' })).toBeVisible()
  })
})
