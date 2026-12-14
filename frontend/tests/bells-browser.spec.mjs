import { test, expect } from '@playwright/test'

// The two "bells": the Today badge counts nudges not yet SEEN (opening Today marks them, Telegram-delivered ones never count), and the strip
// under the header shows the next reminder with a clear time ("in 4 days", "overdue 2 days"), opens on tap, and can be marked done.
// API mocked. Both at phone (390x844) and desktop (1440x900).
const A = '00000000-0000-4000-8000-000000000001'
const aThread = '10000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'
const N = (i) => `30000000-0000-4000-8000-00000000000${i}`
const DAY = 24 * 3600_000

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

const nudge = (i, extra = {}) => ({ id: N(i), user_id: A, nudge_type: 'goal', message: `Nudge ${i}`, priority: 'medium', delivered_at: new Date(Date.now() - i * 60_000).toISOString(), actioned: false, ...extra })

async function setup(page, state) {
  const seen = { seenPosts: [], done: [], reminderQueries: [] }
  await page.addInitScript(({ key, initial, A, aThread }) => {
    if (!sessionStorage.getItem('booted')) {
      localStorage.setItem(key, JSON.stringify(initial))
      localStorage.setItem(`jarvis_thread_id:${A}`, aThread)
      sessionStorage.setItem('booted', '1')
    }
  }, { key: authKey, initial: session(A), A, aThread })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    const p = url.pathname
    if (p === '/users/profile') return json({ display_name: 'Test User' })
    if (p === '/conversations') return json([{ id: aThread, title: 'Thread A', created_at: '2026-12-01T00:00:00Z', last_message_at: '2026-12-01T00:00:00Z' }])
    if (p === `/conversations/${aThread}`) return json({ id: aThread })
    if (p === `/conversations/${aThread}/messages`) return json({ messages: [{ role: 'assistant', content: 'Welcome back.' }] })
    if (p === '/world-state') return json({ temporal: { timezone: 'Africa/Lagos' }, location: { city: 'Exampleton' }, environment: { weather: { temp_c: 24, condition: 'Clouds' } } })
    if (p === '/nudges/seen' && req.method() === 'POST') { seen.seenPosts.push(req.postDataJSON().ids); return json({ stored: false }) }
    if (p === '/nudges') return json(state.nudges)
    if (p === '/reminders') { seen.reminderQueries.push(url.search); return json(state.reminders) }
    const doneMatch = p.match(/^\/reminders\/([^/]+)\/done$/)
    if (doneMatch && req.method() === 'POST') { seen.done.push(doneMatch[1]); state.reminders = state.reminders.filter(r => r.id !== doneMatch[1]); return json({ status: 'done' }) }
    return json({})
  })
  await page.goto('/')
  await expect(page.getByText('Welcome back.').first()).toBeVisible()
  return seen
}

async function size(locator, name) {
  const box = await locator.boundingBox()
  expect(box.height, name).toBeGreaterThanOrEqual(44)
  expect(box.width, name).toBeGreaterThanOrEqual(44)
}

for (const [label, use] of [['phone 390', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }], ['desktop 1440', { viewport: { width: 1440, height: 900 } }]]) {
  test.describe(label, () => {
    test.use(use)

    test('the badge counts unseen nudges only; opening Today clears it and it stays cleared; a new nudge counts again', async ({ page }) => {
      const state = { nudges: [nudge(1), nudge(2), nudge(3, { seen: true })], reminders: [] }       // 3 = already delivered on Telegram
      const seen = await setup(page, state)
      const bell = page.getByRole('button', { name: /^Today/ })
      await expect(bell).toHaveAccessibleName('Today (2)')
      await bell.click()
      await expect(page.getByText('Nudge 1').first()).toBeVisible()
      await expect.poll(() => seen.seenPosts.flat().sort()).toEqual([N(1), N(2)].sort())
      await expect(page.getByRole('button', { name: /^Today/ })).toHaveAccessibleName('Today')

      await page.reload()
      await expect(page.getByText('Welcome back.').first()).toBeVisible()
      await expect(page.getByRole('button', { name: /^Today/ })).toHaveAccessibleName('Today')
      state.nudges = [nudge(4), ...state.nudges]
      await page.reload()
      await expect(page.getByRole('button', { name: /^Today/ })).toHaveAccessibleName('Today (1)')
    })

    test('the strip shows the latest overdue reminder ("overdue 2 days"), opens on tap, and Mark done moves to the next ("in 4 days")', async ({ page }) => {
      const state = { nudges: [], reminders: [
        { id: 'r-overdue', title: 'Pay the rent', scheduled_at: new Date(Date.now() - 2 * DAY - 3600_000).toISOString() },
        { id: 'r-gym', title: 'Gym time', scheduled_at: new Date(Date.now() + 4 * DAY + 3600_000).toISOString() },
      ] }
      const seen = await setup(page, state)
      expect(seen.reminderQueries[0]).toBe('?overdue_days=7')
      const chip = page.getByRole('button', { name: /^Next reminder/ })
      await expect(chip).toHaveAccessibleName('Next reminder: Pay the rent, overdue 2 days')
      await size(chip, 'reminder chip')
      await chip.click()
      const sheet = page.getByRole('dialog', { name: 'Reminder' })
      await expect(sheet).toBeVisible()
      await expect(sheet.getByText('overdue 2 days')).toBeVisible()
      const done = sheet.getByRole('button', { name: 'Mark "Pay the rent" done' })
      await size(done, 'Mark done')
      await done.click()
      await expect.poll(() => seen.done).toEqual(['r-overdue'])
      await expect(sheet).toHaveCount(0)
      await expect(page.getByRole('button', { name: /^Next reminder/ })).toHaveAccessibleName('Next reminder: Gym time, in 4 days')
      await expect(page.getByRole('button', { name: 'Location and conditions' })).toBeVisible()
    })

    test('stale reminders (overdue more than 7 days) and an empty list show no item', async ({ page }) => {
      await setup(page, { nudges: [], reminders: [{ id: 'old', title: 'Ancient', scheduled_at: new Date(Date.now() - 9 * DAY).toISOString() }] })
      await expect(page.getByRole('button', { name: 'Location and conditions' })).toBeVisible()
      await expect(page.getByRole('button', { name: /^Next / })).toHaveCount(0)
    })
  })
}
