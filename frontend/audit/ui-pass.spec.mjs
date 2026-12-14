// UI pass screenshots + metrics (manual, not part of CI). Same mocked API as tests/ux-browser.spec.mjs.
//   cd frontend && $env:UI_PASS_OUT='<folder>'; npx playwright test -c audit/ui-pass.config.mjs
// Writes <folder>/<screen>.png and <folder>/metrics.json: per screen, controls under 44x44, text under 12px, text below 4.5:1 contrast
// (3:1 for 18px+ / 14px+ bold), and whether the page scrolls sideways.
import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const OUT = process.env.UI_PASS_OUT || path.join(process.cwd(), 'audit', 'results', 'ui-pass')
fs.mkdirSync(OUT, { recursive: true })
const A = '00000000-0000-4000-8000-000000000001'
const aThread = '10000000-0000-4000-8000-000000000001'

const REPLY = [
  "Here's your week at a glance.", '', '**Monday**', '- 09:00 Stand-up with the platform team', '- 14:30 Dentist (Lekki Phase 1)', '',
  '**Tuesday**', '- Thesis chapter 3 draft due', '', '| Day | Meetings | Focus |', '|---|---|---|', '| Mon | 2 | Thesis |', '| Tue | 0 | Thesis |',
  '| Wed | 4 | Hiring |', '', '```python', 'print("hello")', '```', '', 'Want me to block two hours on Tuesday for the [draft](https://example.com/doc)?',
].join('\n')
const MESSAGES = [{ role: 'user', content: 'What does my week look like?' }, { role: 'assistant', content: REPLY }]
const NUDGES = [
  { id: 'n1', nudge_type: 'morning_briefing', priority: 'high', message: "Good morning. 31°C and rain likely after 4pm. Ada's birthday is in 2 days.", delivered_at: '2026-12-14T07:00:00Z' },
  { id: 'n2', nudge_type: 'reminder', priority: 'medium', message: 'Reminder: stretch', delivered_at: '2026-12-14T08:00:00Z' },
  { id: 'n3', nudge_type: 'goal', priority: 'low', message: "You haven't made progress on 'Finish the thesis' in 9 days. Want to pick it up?", delivered_at: '2026-12-14T06:00:00Z' },
]
const CONVERSATIONS = [
  { id: aThread, title: 'Week planning', created_at: '2026-12-14T08:00:00Z', last_message_at: new Date().toISOString() },
  { id: '10000000-0000-4000-8000-000000000002', title: 'Telegram · Mon 14 Dec', created_at: '2026-12-14T09:00:00Z', last_message_at: new Date(Date.now() - 3600e3).toISOString() },
  { id: '10000000-0000-4000-8000-000000000003', title: 'Thesis outline', created_at: '2026-12-10T09:00:00Z', last_message_at: '2026-12-10T09:00:00Z' },
]

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

async function setup(page, { messages = MESSAGES } = {}) {
  await page.addInitScript(({ initial, A, aThread }) => {
    localStorage.setItem('sb-phase1-auth-token', JSON.stringify(initial))
    localStorage.setItem(`jarvis_thread_id:${A}`, aThread)
  }, { initial: session(A), A, aThread })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3109') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    const p = url.pathname
    if (p === '/users/profile') return json({ display_name: 'Clifford', timezone: 'Africa/Lagos' })
    if (p === '/conversations') return json(CONVERSATIONS)
    if (p.startsWith('/conversations/') && p.endsWith('/messages')) return json({ messages })
    if (p.startsWith('/conversations/')) return json({ id: aThread })
    if (p === '/context/update') return json({ status: 'ok' })
    if (p === '/world-state') return json({ temporal: { timezone: 'Africa/Lagos', time_of_day: 'afternoon' }, location: { city: 'Lagos' }, environment: { weather: { temp_c: 31, condition: 'Clouds' } } })
    if (p === '/nudges') return json(NUDGES)
    if (p === '/reminders') return json([])
    if (p === '/briefing/morning') return json({})
    if (p === '/connections') return json({ google: { configured: true }, services: [
      { provider: 'google_gmail', label: 'Gmail', can: 'Read and search your email.', status: 'connected', account_email: 'owner@example.invalid', last_error: null },
      { provider: 'google_calendar', label: 'Calendar', can: 'See and add events.', status: 'connected', account_email: 'owner@example.invalid', last_error: null },
      { provider: 'google_drive', label: 'Drive', can: 'Find your files.', status: 'needs_reconnect', account_email: null, last_error: 'revoked' }] })
    if (p === '/portfolio/status') return json({ enabled: true, connected: true, last_version: 129, last_synced_at: '2026-12-03T01:00:00Z', last_error: null, chunks: 7 })
    if (p === '/context/latest') return json({ location: { area: 'Lekki', city: 'Lagos', country: 'Nigeria' }, _meta: { fix_source: 'gps', fix_time_ms: Date.now() - 7 * 60000, fix_accuracy_m: 18 } })
    if (p === '/telegram/link') return json({ linked: true, linked_at: '2026-12-14T09:26:20Z', bot_username: 'jarvis_test_bot' })
    if (p === '/telegram/link') return json({ linked: true, linked_at: '2026-12-14T09:26:20Z', bot_username: 'jarvis_test_bot' })
    return json({})
  })
}

async function metrics(page) {
  return page.evaluate(() => {
    const parse = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const [r, g, b, a = '1'] = m[1].split(/[ ,/]+/).filter(Boolean); return [+r, +g, +b, +a] }
    const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b) }
    const bgOf = (el) => {
      const layers = []
      for (let n = el; n; n = n.parentElement) { const c = parse(getComputedStyle(n).backgroundColor); if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break } }
      let out = [10, 10, 15]
      for (const [r, g, b, a] of layers.reverse()) out = [r * a + out[0] * (1 - a), g * a + out[1] * (1 - a), b * a + out[2] * (1 - a)]
      return out
    }
    const visible = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && +cs.opacity > 0.05 }
    const small = [], lowContrast = [], smallText = []
    for (const el of document.querySelectorAll('button, a[href], input, textarea, select, [role="button"], [role="switch"]')) {
      if (!visible(el)) continue
      const r = el.getBoundingClientRect()
      if (r.width < 44 || r.height < 44) small.push(`${(el.getAttribute('aria-label') || el.innerText || el.tagName).trim().slice(0, 40)} ${Math.round(r.width)}x${Math.round(r.height)}`)
    }
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
    const seen = new Set()
    for (let t = walker.nextNode(); t; t = walker.nextNode()) {
      const el = t.parentElement
      if (!el || seen.has(el) || !t.textContent.trim() || !visible(el)) continue
      seen.add(el)
      const cs = getComputedStyle(el); const size = parseFloat(cs.fontSize); const fg = parse(cs.color)
      if (size < 12) smallText.push(`${t.textContent.trim().slice(0, 30)} ${size}px`)
      if (!fg) continue
      const bg = bgOf(el); const a = fg[3]; const mixed = [fg[0] * a + bg[0] * (1 - a), fg[1] * a + bg[1] * (1 - a), fg[2] * a + bg[2] * (1 - a)]
      const [l1, l2] = [lum(mixed), lum(bg)].sort((x, y) => y - x); const ratio = (l1 + 0.05) / (l2 + 0.05)
      const large = size >= 18 || (size >= 14 && +cs.fontWeight >= 600)
      if (ratio < (large ? 3 : 4.5)) lowContrast.push(`${t.textContent.trim().slice(0, 30)} ${ratio.toFixed(2)}`)
    }
    return { smallTargets: small, smallText, lowContrast, sidewaysScroll: document.documentElement.scrollWidth > window.innerWidth + 1 }
  })
}

const results = {}
async function shot(page, name) {
  await page.waitForTimeout(400)
  await page.screenshot({ path: path.join(OUT, `${name}.png`) })
  results[name] = await metrics(page)
}

for (const [vp, size] of [['phone', { width: 390, height: 844 }], ['desktop', { width: 1440, height: 900 }]]) {
  test.describe(vp, () => {
    test.use(vp === 'phone' ? { viewport: size, hasTouch: true, isMobile: true } : { viewport: size })

    test(`${vp}: chat screens`, async ({ page }) => {
      await setup(page, { messages: [] })
      await page.goto('/')
      await expect(page.getByLabel('Message JARVIS')).toBeVisible()
      await shot(page, `${vp}-chat-empty`)
      await page.unroute('**/*'); await setup(page)
      await page.goto('/')
      await expect(page.getByText('Stand-up with the platform team').first()).toBeVisible()
      await shot(page, `${vp}-chat-conversation`)
      // Desktop: the conversation list is a column open by default (B1); before B1 it had to be opened. Phone: a drawer.
      const toggle = page.getByRole('button', { name: 'Conversations', exact: true })
      if (vp === 'phone' || (await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click()
      await shot(page, `${vp}-chat-drawer`)
      await page.keyboard.press('Escape')
      await page.goto('/')
      await expect(page.getByText('Stand-up with the platform team').first()).toBeVisible()
      await page.getByRole('button', { name: /^(Nudges|Today)/ }).first().click()
      await expect(page.getByText('Reminder: stretch')).toBeVisible()
      await shot(page, `${vp}-chat-today`)
    })

    test(`${vp}: cards in chat (NEXT_PUBLIC_GENUI=1)`, async ({ page }) => {
      const cards = [
        { type: 'weather', version: 1, props: { place: 'Lekki', temp_c: 31, condition: 'Clouds', rain_chance: 0.7, raining_now: false } },
        { type: 'calendar_day', version: 1, props: { range: 'today', day: '2026-12-14', events: [
          { title: 'Stand-up with the platform team', start: '2026-12-14T09:00:00+01:00', end: '2026-12-14T09:15:00+01:00', all_day: false, location: null },
          { title: 'Dentist', start: '2026-12-14T14:30:00+01:00', end: '2026-12-14T15:15:00+01:00', all_day: false, location: 'Lekki Phase 1' }] } },
        { type: 'email_list', version: 1, props: { messages: [
          { from: 'GitHub <noreply@github.com>', subject: 'CI passed on main', date: 'Mon', ms: Date.now() - 3600e3 },
          { from: 'Bank <alerts@bank.example>', subject: 'Your statement is ready', date: 'Mon', ms: Date.now() - 7200e3 }] } },
      ]
      await setup(page, { messages: [] })
      const body = [{ tool: { name: 'get_world_state', status: 'done' } }, { ui: cards[0] }, { tool: { name: 'calendar_list', status: 'done' } }, { ui: cards[1] },
        { tool: { name: 'gmail_search', status: 'done' } }, { ui: cards[2] }, { content: 'Warm and likely to rain this afternoon. Two things on the calendar, and two new emails.' }]
        .map(e => `data: ${JSON.stringify(e)}\n\n`).join('') + 'data: [DONE]\n\n'
      await page.route('https://phase1-api.invalid/agent', route => route.fulfill({ headers: { 'access-control-allow-origin': '*' }, contentType: 'text/event-stream', body }))
      await page.goto('/')
      const box = page.getByLabel('Message JARVIS')
      await box.fill("What's my day like?"); await box.press('Enter')
      await expect(page.getByText('Two things on the calendar', { exact: false })).toBeVisible()
      await shot(page, `${vp}-chat-cards`)
    })

    test(`${vp}: settings`, async ({ page }) => {
      await setup(page)
      await page.goto('/settings')
      await page.waitForTimeout(1200)
      await shot(page, `${vp}-settings`)
      // Sectioned Settings (UI pass D). Before D these addresses did not exist and showed the 404 page.
      for (const [path, name] of [['/settings/connections', 'connections'], ['/settings/notifications', 'notifications'], ['/settings/connections/google_gmail', 'gmail']]) {
        await page.goto(path)
        await page.waitForTimeout(1000)
        await shot(page, `${vp}-settings-${name}`)
      }
    })
  })
}

test.afterAll(() => {
  const file = path.join(OUT, 'metrics.json')
  const prev = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : {}
  fs.writeFileSync(file, JSON.stringify({ ...prev, ...results }, null, 1))
})
