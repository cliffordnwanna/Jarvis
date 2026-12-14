import { test, expect } from '@playwright/test'

// Real Chromium with a FAKE microphone (flags in playwright.config.mjs): the genuine MediaRecorder / getUserMedia path runs, while the
// API is mocked. Proves: record -> upload -> text in the composer, the API is prewarmed, tab-hidden releases the mic and uploads nothing,
// "send immediately", and read-aloud.

const A = '00000000-0000-4000-8000-000000000001'
const aThread = '10000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const encode = (value) => Buffer.from(JSON.stringify(value)).toString('base64url')
  return {
    access_token: `${encode({ alg: 'HS256', typ: 'JWT' })}.${encode({ sub: userId, exp })}.synthetic`,
    refresh_token: 'synthetic-refresh', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} },
  }
}

// A valid 0.25 s silent WAV, so the browser can really decode and "play" the read-aloud response.
function silentWav() {
  const rate = 8000, samples = rate / 4, data = Buffer.alloc(samples * 2), header = Buffer.alloc(44)
  header.write('RIFF', 0); header.writeUInt32LE(36 + data.length, 4); header.write('WAVEfmt ', 8)
  header.writeUInt32LE(16, 16); header.writeUInt16LE(1, 20); header.writeUInt16LE(1, 22); header.writeUInt32LE(rate, 24)
  header.writeUInt32LE(rate * 2, 28); header.writeUInt16LE(2, 32); header.writeUInt16LE(16, 34); header.write('data', 36)
  header.writeUInt32LE(data.length, 40)
  return Buffer.concat([header, data])
}

async function setup(page, { transcript = 'who is my sister' } = {}) {
  const seen = { transcribe: [], speak: [], agent: [], health: 0, unexpected: [] }
  await page.addInitScript(({ key, initial, A, aThread }) => {
    localStorage.setItem(key, JSON.stringify(initial))
    localStorage.setItem(`jarvis_thread_id:${A}`, aThread)
    localStorage.setItem('jarvis_thread_id', aThread)
    // Track every microphone track so a test can prove the mic was released.
    window.__tracks = []
    const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async (c) => { const s = await original(c); s.getTracks().forEach(t => window.__tracks.push(t)); return s }
  }, { key: authKey, initial: session(A), A, aThread })
  await page.route('**/*', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') { seen.unexpected.push(url.origin); return route.abort() }
    const headers = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }
    const json = (data, status = 200) => route.fulfill({ status, headers, json: data })
    if (request.method() === 'OPTIONS') return json({})
    if (url.pathname === '/health') { seen.health++; return json({ status: 'ok' }) }
    if (url.pathname === '/users/profile') return json({ display_name: 'Account A' })
    if (url.pathname === '/conversations') return json([{ id: aThread, title: 'Thread A' }])
    if (url.pathname === `/conversations/${aThread}`) return json({ id: aThread })
    if (url.pathname === `/conversations/${aThread}/messages`) return json({ messages: [{ role: 'assistant', content: 'Your sister is **Dalia**. She works at City General Hospital in Springfield, and her birthday is in October. You last spoke to her two weeks ago, so a call might be nice. See https://example.invalid/x' }] })
    if (url.pathname === '/context/update') return json({ status: 'ok' })
    if (url.pathname === '/world-state') return json({ temporal: {}, location: {}, environment: {} })
    if (url.pathname === '/nudges') return json([])
  if (url.pathname === '/reminders') return json([])
    if (url.pathname === '/transcribe') {
      const body = request.postDataBuffer()
      seen.transcribe.push({ type: request.headers()['content-type'], bytes: body ? body.length : 0, auth: !!request.headers().authorization })
      return json({ text: transcript, duration_s: 1.2, language: 'en' })
    }
    if (url.pathname === '/speak') {
      seen.speak.push(request.postDataJSON())
      return route.fulfill({ status: 200, headers: { ...headers, 'cache-control': 'no-store' }, contentType: 'audio/wav', body: silentWav() })
    }
    if (url.pathname === '/agent') {
      seen.agent.push(request.postDataJSON())
      return route.fulfill({ headers, contentType: 'text/event-stream', body: 'data: {"content":"Hello"}\n\ndata: [DONE]\n\n' })
    }
    seen.unexpected.push(url.pathname)
    return route.abort()
  })
  await page.goto('/')
  await expect(page.getByText(/Your sister is/)).toBeVisible()
  return seen
}

test('dictate: tap, speak, tap -> text lands in the composer for editing; API prewarmed; mic released', async ({ page }) => {
  const seen = await setup(page)
  await page.getByRole('button', { name: 'Dictate a message' }).click()
  await expect(page.getByRole('button', { name: 'Stop recording' })).toBeVisible()
  await page.waitForTimeout(1500)
  expect(seen.health).toBeGreaterThanOrEqual(1)                       // prewarm fired when recording started
  await page.getByRole('button', { name: 'Stop recording' }).click()
  await expect(page.locator('textarea')).toHaveValue('who is my sister')
  expect(seen.agent).toEqual([])                                       // review first: nothing sent
  expect(seen.transcribe).toHaveLength(1)
  expect(seen.transcribe[0].type).toMatch(/^audio\/(webm|ogg|mp4)/)
  expect(seen.transcribe[0].bytes).toBeGreaterThan(500)
  expect(seen.transcribe[0].auth).toBe(true)
  const live = await page.evaluate(() => window.__tracks.filter(t => t.readyState === 'live').length)
  expect(live).toBe(0)                                                 // microphone fully released after stop
  expect(seen.unexpected).toEqual([])
})

test('leaving the tab while recording releases the mic and uploads nothing', async ({ page }) => {
  const seen = await setup(page)
  await page.getByRole('button', { name: 'Dictate a message' }).click()
  await expect(page.getByRole('button', { name: 'Stop recording' })).toBeVisible()
  await page.waitForTimeout(600)
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect(page.getByRole('button', { name: 'Dictate a message' })).toBeVisible()
  const live = await page.evaluate(() => window.__tracks.filter(t => t.readyState === 'live').length)
  expect(live).toBe(0)
  await page.waitForTimeout(500)
  expect(seen.transcribe).toEqual([])
  await expect(page.locator('textarea')).toHaveValue('')
})

test('"send immediately" sends the dictated text as a normal chat message', async ({ page }) => {
  const seen = await setup(page, { transcript: 'what is atlas' })
  await page.evaluate(() => localStorage.setItem('jarvis_dictation_send', '1'))     // the preference lives in Settings now; the chat page only reads it
  await page.reload()
  await page.getByRole('button', { name: 'Dictate a message' }).click()
  await page.waitForTimeout(1200)
  await page.getByRole('button', { name: 'Stop recording' }).click()
  await expect(page.getByText('Hello', { exact: true })).toBeVisible()
  expect(seen.agent).toHaveLength(1)
  expect(seen.agent[0].messages).toEqual([{ role: 'user', content: 'what is atlas' }])
  await page.reload()
  await page.getByRole('button', { name: 'Conversations', exact: true }).click()
  await expect(page.getByLabel('Send dictated messages immediately')).toHaveCount(0)   // no longer in the chat's sidebar: it is in Settings
})

test('read aloud plays in pieces: a short first piece, then the rest; nothing is requested before the tap', async ({ page }) => {
  const seen = await setup(page)
  await page.waitForTimeout(500)
  expect(seen.speak).toEqual([])
  await page.getByRole('button', { name: 'Read this reply aloud' }).click()
  await expect.poll(() => seen.speak.length).toBeGreaterThanOrEqual(2)           // first piece, then the prefetched next one
  expect(seen.speak[0].text).toBe('Your sister is Dalia.')                           // short first piece, sent as plain text (UI A2; the server also strips markdown)
  expect(seen.speak[1].text).toContain('City General Hospital')
  expect(seen.speak.map(s => s.text).join(' ')).not.toContain('example.invalid/x\n')
  await expect(page.getByRole('button', { name: 'Read this reply aloud' })).toBeVisible({ timeout: 15000 })   // back to idle after the last piece
  await expect(page.locator('p[role="alert"]')).toHaveCount(0)
})

test('tapping stop while reading cancels the remaining pieces', async ({ page }) => {
  const seen = await setup(page)
  await page.getByRole('button', { name: 'Read this reply aloud' }).click()
  await expect.poll(() => seen.speak.length).toBeGreaterThanOrEqual(1)
  await page.getByRole('button', { name: /Stop reading|Read this reply aloud/ }).click()
  const countAtStop = seen.speak.length
  await page.waitForTimeout(1200)
  expect(seen.speak.length).toBeLessThanOrEqual(countAtStop + 1)                     // at most the one already in flight
  await expect(page.getByRole('button', { name: 'Read this reply aloud' })).toBeVisible()
})
test('unplayable read-aloud audio shows a message and raises no unhandled error', async ({ page }) => {
  const pageErrors = []
  page.on('pageerror', e => pageErrors.push(String(e)))
  await setup(page)
  await page.unroute('**/*')
  await page.route('**/*', async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/speak') return route.fulfill({ status: 200, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }, contentType: 'audio/wav', body: 'this is not audio' })
    return route.fallback()
  })
  await page.getByRole('button', { name: 'Read this reply aloud' }).click()
  await expect(page.locator('p[role="alert"]')).toContainText('Read aloud failed')
  await expect(page.getByRole('button', { name: 'Read this reply aloud' })).toBeVisible()
  expect(pageErrors).toEqual([])
})
test('a failed transcription shows a message and leaves the composer untouched', async ({ page }) => {
  const seen = await setup(page)
  await page.unroute('**/*')
  await page.route('**/*', async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname === '/transcribe') return route.fulfill({ status: 502, headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }, json: { detail: 'Speech service failed' } })
    return route.fallback()
  })
  await page.getByRole('button', { name: 'Dictate a message' }).click()
  await page.waitForTimeout(1200)
  await page.getByRole('button', { name: 'Stop recording' }).click()
  await expect(page.locator('p[role="alert"]')).toContainText('Transcription failed')
  await expect(page.locator('textarea')).toHaveValue('')
  void seen
})
