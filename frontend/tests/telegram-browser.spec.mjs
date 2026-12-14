import { test, expect } from '@playwright/test'

// Settings > Notifications > Telegram, with the API mocked: hidden when the server does not offer it (404), Link shows the code, the bot
// and a 10-minute countdown and turns into "Linked" once the bot has the code; Unlink; a failed status call shows Retry. Every control is 44px.
const A = '00000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

async function open(page, telegram) {
  const calls = []
  await page.addInitScript(({ key, initial }) => localStorage.setItem(key, JSON.stringify(initial)), { key: authKey, initial: session(A) })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    if (url.pathname === '/telegram/link') {
      calls.push(req.method())
      const [status, body] = telegram(req.method(), calls)
      return json(body, status)
    }
    if (url.pathname === '/users/profile') return json({ display_name: 'Clifford' })
    if (url.pathname === '/context/latest') return json({ location: {}, _meta: {} })
    return json({ detail: 'Not found' }, 404)
  })
  await page.goto('/settings/notifications')
  return calls
}

const off = { linked: false, linked_at: null, bot_username: 'jarvis_test_bot' }
const on = { linked: true, linked_at: '2026-12-14T09:00:00+00:00', bot_username: 'jarvis_test_bot' }
const code = () => ({ code: 'ABCD2345', expires_at: new Date(Date.now() + 10 * 60000).toISOString(), bot_username: 'jarvis_test_bot',
  deep_link: 'https://t.me/jarvis_test_bot?start=ABCD2345' })

async function size(page, name) {
  const box = await page.getByRole(name.role || 'button', { name: name.name || name, exact: true }).boundingBox()
  expect(box.height, String(name.name || name)).toBeGreaterThanOrEqual(44)
  expect(box.width, String(name.name || name)).toBeGreaterThanOrEqual(44)
}

test.describe('settings: telegram', () => {
  test('hidden when the server does not offer Telegram (the rest of Notifications stays)', async ({ page }) => {
    const calls = await open(page, () => [404, { detail: 'Not found' }])
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible()
    await expect.poll(() => calls.length).toBeGreaterThan(0)                                    // the status was asked for and answered 404
    await expect(page.getByText('22:00 – 06:30')).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Telegram' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Link Telegram' })).toHaveCount(0)
  })

  test('link: shows the code, the bot and a countdown, then Linked once the bot has the code', async ({ page }) => {
    let linked = false
    const calls = await open(page, (method) => method === 'POST' ? [200, code()] : [200, linked ? on : off])
    await expect(page.getByRole('heading', { name: 'Telegram' })).toBeVisible()
    await expect(page.getByRole('img', { name: 'Not connected' })).toBeVisible()
    await size(page, 'Link Telegram')
    await page.getByRole('button', { name: 'Link Telegram', exact: true }).click()
    await expect(page.getByTestId('telegram-code')).toHaveText('ABCD2345')
    await expect(page.getByText('@jarvis_test_bot')).toBeVisible()
    await expect(page.getByRole('link', { name: 'Open Telegram' })).toHaveAttribute('href', 'https://t.me/jarvis_test_bot?start=ABCD2345')
    await size(page, { role: 'link', name: 'Open Telegram' })
    await expect(page.getByTestId('telegram-countdown')).toHaveText(/^Expires in (10:00|9:5\d)$/)
    linked = true
    await expect(page.getByText(/^Linked \d/)).toBeVisible({ timeout: 10000 })            // polled while the code is showing
    await expect(page.getByRole('status')).toHaveText('Linked. JARVIS can message you on Telegram.')
    await expect(page.getByTestId('telegram-code')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Unlink Telegram' })).toBeVisible()
    expect(calls.filter((m) => m === 'POST')).toHaveLength(1)
  })

  test('an expired code says so and offers a new one', async ({ page }) => {
    await open(page, (method) => method === 'POST' ? [200, { ...code(), expires_at: new Date(Date.now() + 1500).toISOString() }] : [200, off])
    await page.getByRole('button', { name: 'Link Telegram', exact: true }).click()
    await expect(page.getByTestId('telegram-code')).toBeVisible()
    await expect(page.getByText('That code expired.')).toBeVisible({ timeout: 5000 })
    await expect(page.getByTestId('telegram-code')).toHaveCount(0)
    await size(page, 'Get a new code')
  })

  test('too many codes shows the server message and no code', async ({ page }) => {
    await open(page, (method) => method === 'POST' ? [429, { detail: 'Too many codes. Wait a few minutes and try again.' }] : [200, off])
    await page.getByRole('button', { name: 'Link Telegram', exact: true }).click()
    await expect(page.getByText('Too many codes. Wait a few minutes and try again.')).toBeVisible()
    await expect(page.getByTestId('telegram-code')).toHaveCount(0)
  })

  test('linked: Unlink sends DELETE and returns to Link', async ({ page }) => {
    let linked = true
    const calls = await open(page, (method) => { if (method === 'DELETE') { linked = false; return [200, { status: 'unlinked' }] } return [200, linked ? on : off] })
    await expect(page.getByRole('img', { name: 'Connected' })).toBeVisible()
    await size(page, 'Unlink Telegram')
    await page.getByRole('button', { name: 'Unlink Telegram', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Link Telegram', exact: true })).toBeVisible()
    expect(calls).toContain('DELETE')
  })

  test('a failing status call is shown with a Retry, never hidden', async ({ page }) => {
    await open(page, () => [500, { detail: 'boom' }])
    await expect(page.getByText("Telegram: couldn't check.")).toBeVisible()
    await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  })
})
