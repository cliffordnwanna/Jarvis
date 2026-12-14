import { test, expect } from '@playwright/test'

// Pins the fixes from docs/FRONTEND_AUDIT.md (touch targets, names, viewport, failure recovery, Stop, offline, desktop column,
// Sync feedback, timezone, login layout shift, offline page). Runs against the dev server with the API mocked.
const A = '00000000-0000-4000-8000-000000000001'
const aThread = '10000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

async function setup(page, { agent, reminders = [], timezone = 'Europe/Paris', signedIn = true, voice = 'limit', messages = [{ role: 'assistant', content: 'Welcome back.' }], nudges = [] } = {}) {
  const seen = { agent: 0, contextUpdates: 0, deleted: [] }
  await page.addInitScript(({ key, initial, A, aThread, signedIn }) => {
    if (signedIn) {
      localStorage.setItem(key, JSON.stringify(initial))
      localStorage.setItem(`jarvis_thread_id:${A}`, aThread)
      localStorage.setItem('jarvis_thread_id', aThread)
    }
  }, { key: authKey, initial: session(A), A, aThread, signedIn })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    const p = url.pathname
    if (p === '/users/profile') return json({ display_name: 'Test User' })
    if (p === '/conversations') return json([{ id: aThread, title: 'Thread A', created_at: '2026-12-01T00:00:00Z', last_message_at: '2026-12-01T00:00:00Z' }])
    if (p === `/conversations/${aThread}`) return json({ id: aThread })
    if (p === `/conversations/${aThread}/messages`) return json({ messages })
    if (p === '/context/update') { seen.contextUpdates++; return json({ status: 'ok' }) }
    if (p === '/world-state') return json({ temporal: { timezone, time_of_day: 'afternoon' }, location: { city: 'Exampleton' }, environment: { weather: { temp_c: 24, condition: 'Clouds' } } })
    if (p === '/nudges') return json(nudges)
    if (p.startsWith('/nudges/') && req.method() === 'DELETE') { seen.deleted.push(p.split('/').pop()); return json({ status: 'dismissed' }) }
    if (p === '/reminders') return json(reminders)
    if (p === '/voice/token' && voice === 'unreachable') { seen.voiceToken = (seen.voiceToken || 0) + 1; return json({ token: 'x.y.z', room: 'jarvis-x', url: 'wss://livekit.invalid', conversation_id: aThread }) }   // a token, but no LiveKit behind it
    if (p === '/voice/token') { seen.voiceToken = (seen.voiceToken || 0) + 1; return json({ detail: 'Live voice is at today\'s limit (30 of 30 minutes). It resets at midnight UTC.' }, 429) }
    if (p === '/agent/deep') { seen.deep = (seen.deep || 0) + 1; seen.deepBody = req.postDataJSON(); return route.fulfill({ headers: h, contentType: 'text/event-stream', body: 'data: {"progress":"Reading 2 pages"}\n\ndata: {"content":"Checked answer [1].\\n\\nSources:\\n1. [Example](https://example.com/a)"}\n\ndata: [DONE]\n\n' }) }
    if (p === '/agent') { seen.agent++; return agent ? agent(route, h, seen.agent) : route.fulfill({ headers: h, contentType: 'text/event-stream', body: 'data: {"content":"Hello"}\n\ndata: [DONE]\n\n' }) }
    return json({})
  })
  await page.goto('/')
  // Replies render as markdown: wait for the last message's first line without its marks (## heading, **bold**).
  if (signedIn) await expect(page.getByText(messages[messages.length - 1].content.split('\n')[0].replace(/[#*`]/g, '').trim().slice(0, 20)).first()).toBeVisible()
  return seen
}

const collectControls = (page) => page.evaluate(() => {
  const out = []
  for (const el of document.querySelectorAll('button, a[href], input, textarea, select, [role="button"]')) {
    const r = el.getBoundingClientRect(); const cs = getComputedStyle(el)
    if (!r.width || !r.height || cs.visibility === 'hidden' || cs.display === 'none') continue
    out.push({ tag: el.tagName.toLowerCase(), w: Math.round(r.width), h: Math.round(r.height),
      name: (el.getAttribute('aria-label') || el.innerText || el.getAttribute('title') || el.getAttribute('placeholder') || '').trim() })
  }
  return out
})

test.describe('phone viewport', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('every control on the home screen is at least 44x44 and has a name', async ({ page }) => {
    await setup(page)
    const controls = await collectControls(page)
    expect(controls.length).toBeGreaterThanOrEqual(7)
    expect(controls.filter(c => c.w < 44 || c.h < 44)).toEqual([])
    expect(controls.filter(c => !c.name)).toEqual([])
    // the read-aloud control and the sidebar rows too
    await page.getByRole('button', { name: 'Conversations', exact: true }).click()
    const sidebar = await collectControls(page)
    expect(sidebar.filter(c => c.tag !== 'input' && (c.w < 44 || c.h < 44))).toEqual([])
  })

  test('a Settings gear sits in the header next to Conversations and opens /settings', async ({ page }) => {
    await setup(page)
    const gear = page.getByRole('link', { name: 'Settings', exact: true })
    await expect(gear).toHaveAttribute('href', '/settings')
    const [g, c] = await Promise.all([gear.boundingBox(), page.getByRole('button', { name: 'Conversations', exact: true }).boundingBox()])
    expect(g.x).toBeLessThan(200)                       // top left, with the conversations button
    expect(g.height).toBeGreaterThanOrEqual(44)
    expect(Math.abs(g.y - c.y)).toBeLessThan(2)
  })

  test('the conversation drawer groups chats by day, closes after a choice and on Escape; Today opens as a bottom sheet', async ({ page }) => {
    await setup(page)
    const drawer = page.getByRole('dialog', { name: 'Conversations' })
    await expect(drawer).toHaveCount(0)                                                 // closed by default on a phone
    await page.getByRole('button', { name: 'Conversations', exact: true }).click()
    await expect(drawer.getByRole('heading', { name: 'Earlier' })).toBeVisible()        // the mocked chat is from 1 Dec 2026
    await expect(drawer.getByRole('button', { name: /Thread A/ })).toHaveAttribute('aria-current', 'page')
    await drawer.getByRole('button', { name: /Thread A/ }).click()
    await expect(drawer).toHaveCount(0)
    await page.getByRole('button', { name: 'Conversations', exact: true }).click()
    await page.keyboard.press('Escape')
    await expect(drawer).toHaveCount(0)
    await page.getByRole('button', { name: 'Today', exact: true }).click()
    const sheet = page.getByRole('dialog', { name: 'Today' })
    await expect(sheet).toBeVisible()
    const box = await sheet.locator('aside').boundingBox()
    expect(Math.round(box.y + box.height)).toBeGreaterThanOrEqual(830)                  // anchored to the bottom of the 844px screen
    expect(Math.round(box.width)).toBe(390)                                             // full width
    await sheet.getByRole('button', { name: 'Close Today' }).click()
    await expect(sheet).toHaveCount(0)
  })

  test('the message box grows with its text up to about 8 lines, then scrolls; it shrinks back after sending', async ({ page }) => {
    await setup(page)
    const box = page.getByLabel('Message JARVIS')
    const h0 = (await box.boundingBox()).height
    await box.fill('one\ntwo\nthree')
    const h3 = (await box.boundingBox()).height
    expect(h3).toBeGreaterThan(h0 + 30)
    await box.fill(Array.from({ length: 20 }, (_, i) => `line ${i}`).join('\n'))
    const hMax = (await box.boundingBox()).height
    expect(hMax).toBeLessThanOrEqual(201)
    expect(await box.evaluate(el => getComputedStyle(el).overflowY)).toBe('auto')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.getByText('Hello', { exact: true })).toBeVisible()
    expect(Math.abs((await box.boundingBox()).height - h0)).toBeLessThan(2)
  })

  test('a new chat offers three suggestions; tapping one sends it', async ({ page }) => {
    const seen = await setup(page, { messages: [{ role: 'assistant', content: 'Welcome back.' }] })
    await page.getByRole('button', { name: 'New chat' }).click()
    const suggestions = page.getByLabel('Suggestions').getByRole('button')
    await expect(suggestions).toHaveCount(3)
    await suggestions.first().click()
    await expect.poll(() => seen.agent).toBe(1)
    await expect(page.locator('div.rounded-2xl', { hasText: "What's on my calendar today?" })).toBeVisible()
    await expect(page.getByLabel('Suggestions')).toHaveCount(0)
  })

  test('reading further up a long chat shows Jump to latest, which returns to the end', async ({ page }) => {
    const messages = Array.from({ length: 30 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `Message number ${i} with enough words to wrap on a phone screen.` }))
    messages.push({ role: 'assistant', content: 'The very last reply.' })
    await setup(page, { messages })
    const jump = page.getByRole('button', { name: 'Jump to latest message' })
    await page.waitForTimeout(800)
    await expect(jump).toHaveCount(0)                                                   // at the end: no button
    await page.getByText('Message number 2 with').scrollIntoViewIfNeeded()
    await expect(jump).toBeVisible()
    await jump.click()
    await expect(page.getByText('The very last reply.')).toBeInViewport()
    await expect(jump).toHaveCount(0)
  })

  test('Today: every control is at least 44x44 with a name; Dismiss removes the nudge on the server', async ({ page }) => {
    const nudges = [
      { id: 'n1', nudge_type: 'goal', priority: 'low', message: "You haven't touched 'Finish the thesis' in 9 days.", delivered_at: '2026-12-14T06:00:00Z' },
      { id: 'n2', nudge_type: 'relationship_birthday', priority: 'high', person_id: 'p1', message: "Ada's birthday is in 2 days.", delivered_at: '2026-12-14T07:00:00Z' },
      { id: 'n3', nudge_type: 'reminder', priority: 'medium', message: 'Reminder: stretch', delivered_at: '2026-12-14T08:00:00Z' },
    ]
    const seen = await setup(page, { nudges })
    await page.getByRole('button', { name: /^Today/ }).click()
    const sheet = page.getByRole('dialog', { name: 'Today' })
    await expect(sheet.getByText('Reminder: stretch')).toBeVisible()
    const controls = await sheet.evaluate(root => [...root.querySelectorAll('button, a[href]')].map(el => {
      const r = el.getBoundingClientRect(); return { name: (el.getAttribute('aria-label') || el.innerText).trim(), w: Math.round(r.width), h: Math.round(r.height) }
    }).filter(c => c.w && c.h))
    expect(controls.filter(c => c.w < 44 || c.h < 44)).toEqual([])
    expect(controls.filter(c => !c.name)).toEqual([])
    for (const name of ['View profile', 'Mark done today']) await expect(sheet.getByRole('button', { name })).toBeVisible()
    await sheet.getByRole('article', { name: 'Reminder: stretch' }).getByRole('button', { name: 'Dismiss' }).click()
    await expect(sheet.getByText('Reminder: stretch')).toHaveCount(0)
    expect(seen.deleted).toEqual(['n3'])
  })

  test('a reply that used tools says which ("Used Calendar · Email"), with friendly names only', async ({ page }) => {
    const body = ['{"tool":{"name":"calendar_list","status":"start"}}', '{"tool":{"name":"calendar_list","status":"done"}}',
      '{"tool":{"name":"gmail_search","status":"start"}}', '{"tool":{"name":"gmail_search","status":"done"}}',
      '{"content":"One meeting at 10, and an email from the bank."}'].map(d => `data: ${d}\n\n`).join('') + 'data: [DONE]\n\n'
    await setup(page, { agent: (route, h) => route.fulfill({ headers: h, contentType: 'text/event-stream', body }) })
    const box = page.getByLabel('Message JARVIS')
    await box.fill("what's today?"); await box.press('Enter')
    await expect(page.getByText('One meeting at 10, and an email from the bank.')).toBeVisible()
    await expect(page.getByTestId('tool-activity').last()).toHaveText('Used Calendar · Email')
    await expect(page.getByText(/calendar_list|gmail_search/)).toHaveCount(0)
  })

  test('deep research shows its steps, then keeps them folded under "Research steps"', async ({ page }) => {
    await setup(page)
    const box = page.getByLabel('Message JARVIS')
    await box.fill('/deep who maintains Mem0'); await box.press('Enter')
    await expect(page.getByRole('link', { name: 'Example' })).toBeVisible()
    const steps = page.locator('details', { hasText: 'Research steps (1)' })
    await expect(steps).toBeVisible()
    expect((await steps.locator('summary').boundingBox()).height).toBeGreaterThanOrEqual(44)
    await steps.locator('summary').click()
    await expect(steps.getByText('Reading 2 pages')).toBeVisible()
  })

  test('cards: a calendar card renders from the stream; hostile text stays text; a malformed card is dropped and the answer still shows', async ({ page }) => {
    const fetched = []
    page.on('request', r => { if (r.url().includes('tracker.invalid')) fetched.push(r.url()) })
    const hostile = '<img src="https://tracker.invalid/x.png" onerror="alert(1)"> **bold** [click](javascript:alert(1))'
    const card = { type: 'calendar_day', version: 1, props: { range: 'today', day: '2026-12-14', events: [
      { title: 'Design review', start: '2026-12-14T10:00:00+01:00', end: '2026-12-14T11:00:00+01:00', all_day: false, location: 'Lekki' },
      { title: hostile, start: '2026-12-14T15:00:00+01:00', end: null, all_day: false, location: null }] } }
    const events = [{ tool: { name: 'calendar_list', status: 'done' } }, { ui: card }, { ui: { type: 'calendar_day', version: 9, props: {} } },
      { ui: { type: 'script', version: 1, props: { html: '<b>x</b>' } } }, { content: 'Two things today.' }]
    const body = events.map(e => `data: ${JSON.stringify(e)}\n\n`).join('') + 'data: [DONE]\n\n'
    await setup(page, { agent: (route, h) => route.fulfill({ headers: h, contentType: 'text/event-stream', body }) })
    const box = page.getByLabel('Message JARVIS')
    await box.fill("what's on today?"); await box.press('Enter')
    await expect(page.getByText('Two things today.')).toBeVisible()
    const cal = page.getByRole('region', { name: 'Calendar: Today' })
    await expect(cal).toHaveCount(1)                                                    // the valid card only; the two bad ones are dropped
    await expect(cal.getByText('Design review')).toBeVisible()
    await expect(cal.getByText('10:00 – 11:00')).toBeVisible()
    await expect(cal.getByText('Lekki')).toBeVisible()
    await expect(cal.getByText(hostile)).toBeVisible()                                 // shown as the literal text...
    await expect(cal.locator('img, a, strong, script')).toHaveCount(0)                 // ...never as an element
    expect(fetched).toEqual([])
  })

  test('pinch-zoom is allowed (no user-scalable=no / maximum-scale)', async ({ page }) => {
    await setup(page)
    const tags = await page.locator('meta[name="viewport"]').evaluateAll(els => els.map(e => e.getAttribute('content')))
    expect(tags).toHaveLength(1)                                        // one viewport tag, not two
    expect(tags[0]).not.toMatch(/user-scalable\s*=\s*no|maximum-scale/i)
    expect(tags[0]).toMatch(/viewport-fit=cover/)
  })

  test('a failed send gives the text back and offers Retry; Retry sends it once', async ({ page }) => {
    await setup(page, { agent: (route, h, n) => n === 1 ? route.fulfill({ status: 500, headers: h, json: { detail: 'boom' } })
      : route.fulfill({ headers: h, contentType: 'text/event-stream', body: 'data: {"content":"Hello there"}\n\ndata: [DONE]\n\n' }) })
    await page.locator('textarea').fill('please do the thing')
    await page.getByRole('button', { name: 'Send message' }).click()
    await expect(page.locator('p[role="alert"]')).toContainText('could not be completed')
    await expect(page.locator('textarea')).toHaveValue('please do the thing')            // nothing was lost
    const bubbles = page.locator('div.rounded-2xl', { hasText: 'please do the thing' })        // conversation bubbles only (the textarea is not one)
    await expect(bubbles).toHaveCount(0)                                                      // the failed bubble was rolled back
    await page.getByRole('button', { name: 'Retry' }).click()
    await expect(page.getByText('Hello there', { exact: true })).toBeVisible()
    await expect(bubbles).toHaveCount(1)                                                      // exactly one user bubble after the retry
    await expect(page.locator('p[role="alert"]')).toHaveCount(0)
  })

  test('Stop cancels a slow reply, restores the text and shows no error', async ({ page }) => {
    await setup(page, { agent: async (route, h) => { await new Promise(r => setTimeout(r, 6000)); try { await route.fulfill({ headers: h, contentType: 'text/event-stream', body: 'data: {"content":"late"}\n\ndata: [DONE]\n\n' }) } catch {} } })
    await page.locator('textarea').fill('slow question')
    await page.getByRole('button', { name: 'Send message' }).click()
    const stop = page.getByRole('button', { name: 'Stop generating' })
    await expect(stop).toBeVisible()
    await stop.click()
    await expect(page.getByRole('button', { name: 'Send message' })).toBeVisible()
    await expect(page.locator('p[role="alert"]')).toHaveCount(0)
    await expect(page.locator('textarea')).toHaveValue('slow question')
  })

  test('going offline shows a banner and coming back removes it', async ({ page, context }) => {
    await setup(page)
    await context.setOffline(true)
    await expect(page.getByRole('status').filter({ hasText: "You're offline" })).toBeVisible()
    await context.setOffline(false)
    await expect(page.getByRole('status').filter({ hasText: "You're offline" })).toHaveCount(0)
  })

  test('Update my location (in the status sheet) gives visible feedback', async ({ page, context }) => {
    await context.grantPermissions(['geolocation'])
    await context.setGeolocation({ latitude: 10, longitude: 20 })
    await setup(page)
    await page.getByRole('button', { name: 'Location and conditions' }).click()
    await expect(page.getByRole('dialog', { name: 'Location and conditions' })).toBeVisible()
    await page.getByRole('button', { name: 'Update my location' }).click()
    await expect(page.getByRole('button', { name: 'Update my location' })).toContainText('Updated')
    await page.keyboard.press('Escape')
    await expect(page.getByRole('dialog')).toHaveCount(0)
  })

  test('the status row is one line that does not scroll sideways, and the header is not crowded', async ({ page }) => {
    await setup(page)
    const row = page.getByRole('button', { name: 'Location and conditions' })
    await expect(row).toContainText('Exampleton')
    expect(await row.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
    const box = await row.boundingBox()
    expect(box.height).toBeLessThan(60)                                   // one row, not a wrapped block
    const header = await page.locator('header').boundingBox()
    expect(header.height).toBeLessThan(64)
    await expect(page.locator('header').getByRole('button')).toHaveCount(3)  // history, New, notifications (Locate moved into the status sheet)
  })

  test('the composer has one action button: Live when empty, Send when typing', async ({ page }) => {
    await setup(page)
    await expect(page.getByRole('button', { name: 'Open live voice conversation' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Send message' })).toHaveCount(0)
    await page.locator('textarea').fill('hello')
    await expect(page.getByRole('button', { name: 'Send message' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Open live voice conversation' })).toHaveCount(0)
    await page.locator('textarea').fill('')
    await expect(page.getByRole('button', { name: 'Open live voice conversation' })).toBeVisible()
  })

  test('with a long conversation the last reply ends above the composer, not under it', async ({ page }) => {
    const messages = Array.from({ length: 24 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `Message number ${i} with some words to fill the line and wrap on a phone screen.` }))
    messages.push({ role: 'assistant', content: 'Your work address is 54 Marina, Lagos.' })
    await setup(page, { messages })
    await page.waitForTimeout(1500)                                        // the list scrolls to the end smoothly
    const last = await page.getByText('Your work address is 54 Marina, Lagos.').boundingBox()
    const actions = await page.getByRole('button', { name: 'Copy this reply' }).last().boundingBox()   // the reply's action row sits below its bubble
    const composer = await page.locator('textarea').boundingBox()
    expect(last.y + last.height).toBeLessThanOrEqual(composer.y)
    expect(actions.y + actions.height).toBeLessThanOrEqual(composer.y)
  })

  test('a reply can be copied', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    await setup(page)
    await page.getByRole('button', { name: 'Copy this reply' }).click()
    await expect(page.getByRole('button', { name: 'Copied' })).toBeVisible()
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('Welcome back.')
  })

  test('Verify with sources re-asks the question in Deep mode, and /deep forces it; plain messages stay on /agent', async ({ page }) => {
    // The server marks an answer with {"web": true} when the web was used or the question looked like an outside fact: only then is Verify offered.
    const agent = (route, h, n) => route.fulfill({ headers: h, contentType: 'text/event-stream',
      body: n === 1 ? 'data: {"content":"Hi."}\n\ndata: [DONE]\n\n' : 'data: {"content":"In 1991."}\n\ndata: {"web":true}\n\ndata: [DONE]\n\n' })
    const seen = await setup(page, { agent })
    const box = page.getByLabel('Message JARVIS')
    await box.fill('hello there'); await box.press('Enter')
    await expect.poll(() => seen.agent).toBe(1)
    await expect(page.getByText('Hi.')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Verify this answer with sources' })).toHaveCount(0)      // a plain answer has no Verify action
    await box.fill('When was Python released?'); await box.press('Enter')
    await expect(page.getByText('In 1991.')).toBeVisible()
    await page.getByRole('button', { name: 'Verify this answer with sources' }).click()
    await expect(page.getByRole('link', { name: 'Example' })).toBeVisible()
    expect(seen.deep).toBe(1)
    expect(seen.deepBody.messages[0].content).toBe('When was Python released?')
    expect(seen.agent).toBe(2)
    await box.fill('/deep who maintains Mem0'); await box.press('Enter')
    await expect.poll(() => seen.deep).toBe(2)
    expect(seen.agent).toBe(2)
    await expect(page.getByRole('button', { name: /Turn on deep research|Deep research/ })).toHaveCount(0)    // the composer toggle is gone
  })

  test('Live voice opens an orb screen at once with mute and close, shows the daily-limit message, and closing returns to the chat', async ({ page }) => {
    const seen = await setup(page)
    const live = page.getByRole('button', { name: 'Open live voice conversation' })
    await live.dispatchEvent('pointerdown')                                            // the prewarm (token fetch) starts before the tap completes
    const t0 = Date.now()
    await live.click()
    const dialog = page.getByRole('dialog', { name: 'Live voice conversation' })
    await expect(dialog).toBeVisible()
    expect(Date.now() - t0).toBeLessThan(1500)                                         // generous for CI; the orb itself renders in the same frame as the tap
    await expect(dialog.locator('.orb')).toBeVisible()
    for (const name of ['Mute microphone', 'End voice conversation']) {
      const box = await dialog.getByRole('button', { name }).boundingBox()
      expect(box.width).toBeGreaterThanOrEqual(44); expect(box.height).toBeGreaterThanOrEqual(44)
    }
    await expect(dialog.getByText(/today's limit/)).toBeVisible()                      // the 429 message from the token endpoint is shown, not a generic failure
    expect(seen.voiceToken).toBeGreaterThanOrEqual(1)
    await dialog.getByRole('button', { name: 'End voice conversation' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(page.getByLabel('Message JARVIS')).toBeVisible()
  })

  test('Live voice is hands-free only: mute and end, no push-to-talk; a start that fails says so and a tap on the orb retries', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })                            // iPhone
    const seen = await setup(page, { voice: 'unreachable' })
    await page.getByRole('button', { name: 'Open live voice conversation' }).click()
    const dialog = page.getByRole('dialog', { name: 'Live voice conversation' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByText("Couldn't start voice. Tap to retry")).toBeVisible({ timeout: 30000 })
    await expect(dialog.getByText(/push to talk/i)).toHaveCount(0)
    await expect(dialog.getByText(/hold the button/i)).toHaveCount(0)
    const buttons = await dialog.getByRole('button').evaluateAll(els => els.map(e => e.getAttribute('aria-label')))
    expect(buttons.filter(b => b !== 'Try voice again').sort()).toEqual(['End voice conversation', 'Mute microphone'])
    await page.screenshot({ path: 'test-results/voice-orb-iphone.png' })
    const before = seen.voiceToken
    await dialog.getByRole('button', { name: 'Try voice again' }).click()
    await expect.poll(() => seen.voiceToken).toBeGreaterThan(before)                   // the tap starts a new attempt
  })

  test('replies are formatted: a table scrolls inside the bubble, code has a copy button, links are safe, raw HTML and images stay inert', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const fetched = []
    page.on('request', r => { if (r.url().includes('tracker.invalid')) fetched.push(r.url()) })
    const reply = [
      '## Your week', '', '**Monday** has `2` meetings.', '', '- Stand-up', '- Dentist', '',
      '| Day | Meetings | Focus | Location | Notes about the day that run long |', '|---|---|---|---|---|',
      '| Monday | 2 | Thesis | Lekki Phase 1 | Dentist after lunch, then the platform stand-up review |', '',
      '```python', 'print("hello")', '```', '',
      'Read [the doc](https://example.com/doc), not [this](javascript:alert(1)).', '',
      '<img src="https://tracker.invalid/a.png" onerror="alert(1)"> ![pixel](https://tracker.invalid/b.png)',
    ].join('\n')
    await setup(page, { messages: [{ role: 'user', content: 'My week?' }, { role: 'assistant', content: reply }] })
    const bubble = page.locator('div.rounded-2xl', { hasText: 'Your week' })
    await expect(bubble.getByRole('heading', { name: 'Your week' })).toBeVisible()
    await expect(bubble.locator('strong', { hasText: 'Monday' })).toBeVisible()
    await expect(bubble.getByRole('listitem')).toHaveCount(2)
    const table = bubble.getByRole('table')
    await expect(table.getByRole('columnheader', { name: 'Meetings' })).toBeVisible()
    const region = bubble.getByRole('region', { name: 'Table' })
    expect(await region.evaluate(el => el.scrollWidth > el.clientWidth)).toBe(true)      // the wide table scrolls inside its box...
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)   // ...never the page
    const link = bubble.getByRole('link', { name: 'the doc' })
    await expect(link).toHaveAttribute('href', 'https://example.com/doc')
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', /noopener/)
    await expect(bubble.getByRole('link', { name: 'this' })).toHaveCount(0)
    await expect(page.locator('a[href^="javascript"]')).toHaveCount(0)
    await expect(bubble.locator('img')).toHaveCount(0)
    await expect(bubble).toContainText('<img src="https://tracker.invalid/a.png"')       // raw HTML shown as text, not run
    await expect(bubble).toContainText('[image: pixel]')
    expect(fetched).toEqual([])
    await bubble.getByRole('button', { name: 'Copy code' }).click()
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe('print("hello")')
    await page.getByRole('button', { name: 'Copy this reply' }).click()
    const copied = await page.evaluate(() => navigator.clipboard.readText())
    expect(copied).toContain('Monday has 2 meetings.')
    expect(copied).not.toMatch(/\*\*|##|```|\]\(/)
  })

  test('a deep-research answer shows its sources as real web links, and a hostile link is never clickable', async ({ page }) => {
    const answer = 'Python was first released in 1991 [1].\n\nSources:\n' +
      '1. [Python (programming language) - Wikipedia](https://en.wikipedia.org/wiki/Python_(programming_language))\n' +
      '2. [bad](javascript:alert(1))\n\nNot verified or limited: 2 pages could not be read.'
    await setup(page, { messages: [{ role: 'user', content: 'When was Python released?' }, { role: 'assistant', content: answer }] })
    const link = page.getByRole('link', { name: 'Python (programming language) - Wikipedia' })
    await expect(link).toBeVisible()
    await expect(link).toHaveAttribute('href', 'https://en.wikipedia.org/wiki/Python_(programming_language)')
    await expect(link).toHaveAttribute('rel', /noopener/)
    await expect(page.getByText('2 pages could not be read')).toBeVisible()
    await expect(page.locator('a[href^="javascript"]')).toHaveCount(0)
  })
})

test.describe('desktop viewport', () => {
  test.use({ viewport: { width: 1280, height: 800 } })

  test('the conversation sits in a readable column, not edge to edge', async ({ page }) => {
    await setup(page)
    const width = await page.locator('.max-w-3xl').first().evaluate(el => Math.round(el.getBoundingClientRect().width))
    expect(width).toBeLessThanOrEqual(768)
    expect(width).toBeGreaterThan(400)
  })

  test('the conversation list, the chat and Today sit side by side, never stacked; collapsing the list is remembered', async ({ page }) => {
    await setup(page)
    const nav = page.getByRole('navigation', { name: 'Conversations' })
    await expect(nav).toBeVisible()                                                     // open by default on desktop
    await page.getByRole('button', { name: 'Today', exact: true }).click()
    const today = page.getByRole('complementary', { name: 'Today' })
    await expect(today).toBeVisible()
    const [n, chat, t] = await Promise.all([nav.boundingBox(), page.locator('.max-w-3xl').first().boundingBox(), today.boundingBox()])
    expect(n.x + n.width).toBeLessThanOrEqual(chat.x + 1)                               // list | chat | Today, left to right
    expect(chat.x + chat.width).toBeLessThanOrEqual(t.x + 1)
    for (const box of [n, t]) { expect(box.y).toBeLessThan(80); expect(box.height).toBeGreaterThan(600) }   // full-height columns, not below the chat
    const composer = await page.getByLabel('Message JARVIS').boundingBox()
    expect(composer.y + composer.height).toBeGreaterThan(700)                          // the composer is still at the bottom of the window
    await page.getByRole('button', { name: 'Hide conversations' }).click()
    await expect(nav).toHaveCount(0)
    await page.reload()
    await expect(page.getByLabel('Message JARVIS')).toBeVisible()
    await expect(nav).toHaveCount(0)
    await page.getByRole('button', { name: 'Conversations', exact: true }).click()
    await expect(nav).toBeVisible()
  })

  test('the status row has no clock (the phone shows the time); with nothing due it shows no countdown either', async ({ page }) => {
    await setup(page, { timezone: 'Pacific/Auckland' })
    const row = page.getByRole('button', { name: 'Location and conditions' })
    await expect(row).toBeVisible()
    expect(await row.innerText()).not.toMatch(/\d{1,2}:\d{2}\s?(AM|PM)/i)
    await expect(page.getByRole('button', { name: /^Next / })).toHaveCount(0)
  })

  test('the status row shows the time until the next reminder, only when one exists', async ({ page }) => {
    await setup(page, { reminders: [{ title: 'Call the bank', scheduled_at: new Date(Date.now() + 135 * 60_000 + 30_000).toISOString() }] })
    const next = page.getByRole('button', { name: /^Next reminder/ })        // its own button beside the location row (tap opens it)
    await expect(next).toContainText('Call the bank')
    await expect(next).toContainText('in 2h')
  })
})

test.describe('login page', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

  test('layout does not shift while the sign-in form mounts, and no same-origin 404s', async ({ page }) => {
    const notFound = []
    page.on('response', r => { if (r.status() === 404 && r.url().startsWith('http://127.0.0.1:3107')) notFound.push(new URL(r.url()).pathname) })
    await page.addInitScript(() => {
      window.__cls = 0
      new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value }).observe({ type: 'layout-shift', buffered: true })
    })
    await setup(page, { signedIn: false }).catch(() => {})
    await page.goto('/login')
    await expect(page.getByRole('button', { name: /Sign in/ }).first()).toBeVisible()
    await page.waitForTimeout(800)
    expect(await page.evaluate(() => window.__cls)).toBeLessThan(0.1)
    expect(notFound).toEqual([])
    // The sign-in form must fit inside the space reserved for it, or the card grows and shifts when the form mounts.
    const fit = await page.evaluate(() => { const form = document.querySelector('form#auth-sign-in'); const wrapper = form.closest('div[class*="min-h-"]'); return { reserved: Math.round(parseFloat(getComputedStyle(wrapper).minHeight)), actual: Math.round(wrapper.getBoundingClientRect().height) } })
    expect(fit.actual).toBe(fit.reserved)
    // every tappable control on the sign-in form is at least 44 px tall
    const controls = await collectControls(page)
    expect(controls.length).toBeGreaterThanOrEqual(5)
    expect(controls.filter(c => c.tag !== 'input' && c.h < 44)).toEqual([])
  })
})

test.describe('offline page (real service worker)', () => {
  test.use({ serviceWorkers: 'allow' })

  test('a failed navigation shows the offline page instead of the browser error', async ({ page, context }) => {
    await setup(page)
    await page.evaluate(() => navigator.serviceWorker.ready)
    await page.waitForTimeout(500)
    await context.setOffline(true)
    await page.goto('/', { waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('heading', { name: "You're offline" })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible()
  })

  test('the worker leaves the API alone: mocked API calls still work with it active', async ({ page }) => {
    const seen = await setup(page)
    await page.evaluate(() => navigator.serviceWorker.ready)
    await page.locator('textarea').fill('hello')
    await page.keyboard.press('Enter')
    await expect(page.getByText('Hello', { exact: true })).toBeVisible()
    expect(seen.agent).toBe(1)
  })
})
