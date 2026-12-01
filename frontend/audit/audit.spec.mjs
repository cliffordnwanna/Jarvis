import { test, devices } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

// Measures, never judges: the output is raw evidence for docs/FRONTEND_AUDIT.md.
// The app's service worker intercepts every fetch and would bypass these API mocks, so it is BLOCKED for the functional runs; it is examined separately.
// (public/sw.js is a pass-through: respondWith(fetch(event.request)) for every request: no caching, no offline support, no push.)
const A = '00000000-0000-4000-8000-000000000001'
const aThread = '10000000-0000-4000-8000-000000000001'
const authKey = 'sb-phase1-auth-token'
const OUT = path.join(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')), 'results')
fs.mkdirSync(OUT, { recursive: true })

const ROUTES = ['/', '/login', '/onboarding', '/people', '/people/new', '/goals', '/calendar', '/settings', '/people/00000000-0000-4000-8000-0000000000aa']
const VIEWPORTS = {
  desktop: { viewport: { width: 1280, height: 800 }, isMobile: false, hasTouch: false },
  phone: { ...devices['iPhone 13'], defaultBrowserType: undefined },
  'phone-landscape': { ...devices['iPhone 13 landscape'], defaultBrowserType: undefined },
}

function session(userId) {
  const exp = Math.floor(Date.now() / 1000) + 3600
  const enc = (v) => Buffer.from(JSON.stringify(v)).toString('base64url')
  return { access_token: `${enc({ alg: 'HS256', typ: 'JWT' })}.${enc({ sub: userId, exp })}.synthetic`, refresh_token: 'r', token_type: 'bearer', expires_in: 3600, expires_at: exp,
    user: { id: userId, aud: 'authenticated', email: 'synthetic@example.invalid', app_metadata: {}, user_metadata: {} } }
}

async function newPage(browser, vpName, { signedIn = true, sw = 'block' } = {}) {
  const { defaultBrowserType, ...opts } = VIEWPORTS[vpName]
  const context = await browser.newContext({ ...opts, serviceWorkers: sw, permissions: ['geolocation', 'microphone'], geolocation: { latitude: 0, longitude: 0 } })
  const page = await context.newPage()
  const log = { console: [], pageErrors: [], failed: [], requests: [] }
  page.on('console', m => { if (['error', 'warning'].includes(m.type())) log.console.push(`${m.type()}: ${m.text().slice(0, 160)}`) })
  page.on('pageerror', e => log.pageErrors.push(String(e).slice(0, 160)))
  page.on('requestfailed', r => log.failed.push(`${r.method()} ${new URL(r.url()).pathname} ${r.failure()?.errorText}`))
  await page.addInitScript(({ key, initial, A, aThread, signedIn }) => {
    if (signedIn) {
      localStorage.setItem(key, JSON.stringify(initial))
      localStorage.setItem(`jarvis_thread_id:${A}`, aThread)
      localStorage.setItem('jarvis_thread_id', aThread)
    }
    window.__perf = { lcp: 0, cls: 0, longTasks: 0, longTaskMs: 0, events: [] }
    new PerformanceObserver(l => { for (const e of l.getEntries()) window.__perf.lcp = Math.round(e.startTime) }).observe({ type: 'largest-contentful-paint', buffered: true })
    new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__perf.cls += e.value }).observe({ type: 'layout-shift', buffered: true })
    new PerformanceObserver(l => { for (const e of l.getEntries()) { window.__perf.longTasks++; window.__perf.longTaskMs += Math.round(e.duration) } }).observe({ type: 'longtask', buffered: true })
    try { new PerformanceObserver(l => { for (const e of l.getEntries()) window.__perf.events.push(Math.round(e.duration)) }).observe({ type: 'event', durationThreshold: 16, buffered: true }) } catch {}
  }, { key: authKey, initial: session(A), A, aThread, signedIn })
  await page.route('**/*', async (route) => {
    const req = route.request(); const url = new URL(req.url())
    if (url.origin === 'http://127.0.0.1:3108') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') return route.abort()
    log.requests.push(url.pathname)
    const h = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }
    const json = (d, s = 200) => route.fulfill({ status: s, headers: h, json: d })
    if (req.method() === 'OPTIONS') return json({})
    const p = url.pathname
    if (p === '/users/profile') return json({ display_name: 'Test User', onboarded: true })
    if (p === '/conversations') return json([{ id: aThread, title: 'Thread A', created_at: '2026-12-01T00:00:00Z', last_message_at: '2026-12-01T00:00:00Z' }])
    if (p === `/conversations/${aThread}`) return json({ id: aThread })
    if (p === `/conversations/${aThread}/messages`) return json({ messages: [{ role: 'user', content: 'Who is my sister?' }, { role: 'assistant', content: 'Your sister is **Dalia**. She works at City General Hospital.' }] })
    if (p === '/world-state') return json({ temporal: { time_of_day: 'afternoon' }, location: { city: 'Exampleton' }, environment: { weather: { temp_c: 24, condition: 'Clouds' } } })
    if (p === '/agent') return route.fulfill({ headers: h, contentType: 'text/event-stream', body: 'data: {"content":"Hello"}\n\ndata: [DONE]\n\n' })
    if (p === '/health') return json({ status: 'ok' })
    if (p === '/nudges' || p === '/people' || p === '/goals') return json([])
    return json({})
  })
  return { page, context, log }
}

const INVENTORY = () => {
  const vw = innerWidth
  const sel = 'button, a[href], input, textarea, select, [role="button"], [role="link"], [tabindex]:not([tabindex="-1"])'
  const out = []
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(); const cs = getComputedStyle(el)
    if (r.width === 0 || r.height === 0 || cs.visibility === 'hidden' || cs.display === 'none') continue
    const name = (el.getAttribute('aria-label') || el.innerText || el.getAttribute('title') || el.getAttribute('placeholder') || el.querySelector('img')?.alt || '').trim().replace(/\s+/g, ' ').slice(0, 40)
    out.push({ tag: el.tagName.toLowerCase(), name, w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.left), right: Math.round(r.right),
      fontPx: ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) ? parseFloat(cs.fontSize) : null, disabled: !!el.disabled })
  }
  return { vw, scrollW: document.documentElement.scrollWidth, count: out.length, items: out }
}

function summarise(inv, isPhone) {
  const small = inv.items.filter(i => (i.w < 44 || i.h < 44))
  return {
    interactive: inv.count,
    nameless: inv.items.filter(i => !i.name && i.tag !== 'input').map(i => `${i.tag} ${i.w}x${i.h}`),
    belowTouchTarget_44px: small.map(i => `${i.tag} "${i.name}" ${i.w}x${i.h}`),
    offscreenRight: inv.items.filter(i => i.right > inv.vw + 1).map(i => `${i.tag} "${i.name}" right=${i.right}`),
    horizontalOverflow: inv.scrollW > inv.vw,
    inputsUnder16px_iosZoomOnFocus: inv.items.filter(i => i.fontPx !== null && i.fontPx < 16).map(i => `${i.tag} "${i.name}" ${i.fontPx}px`),
  }
}

test('audit: every route, every viewport', async ({ browser }) => {
  const results = {}
  for (const vp of Object.keys(VIEWPORTS)) {
    results[vp] = {}
    for (const route of ROUTES) {
      const { page, context, log } = await newPage(browser, vp, { signedIn: route !== '/login' })
      const started = Date.now()
      const resp = await page.goto(route, { waitUntil: 'load' }).catch(e => ({ status: () => 0, error: String(e) }))
      await page.waitForTimeout(1500)
      const perf = await page.evaluate(() => {
        const nav = performance.getEntriesByType('navigation')[0] || {}
        const fcp = performance.getEntriesByName('first-contentful-paint')[0]
        return { ...window.__perf, cls: Math.round(window.__perf.cls * 1000) / 1000, fcp: fcp ? Math.round(fcp.startTime) : null,
          domContentLoaded: Math.round(nav.domContentLoadedEventEnd || 0), load: Math.round(nav.loadEventEnd || 0), transferKB: Math.round((nav.transferSize || 0) / 1024) }
      })
      const inv = await page.evaluate(INVENTORY)
      const text = (await page.innerText('body').catch(() => '')).replace(/\s+/g, ' ').trim()
      results[vp][route] = {
        status: resp.status(), finalUrl: new URL(page.url()).pathname, wallMs: Date.now() - started, perf,
        bodyTextPreview: text.slice(0, 90), ...summarise(inv, vp !== 'desktop'),
        consoleProblems: [...new Set(log.console)].slice(0, 8), pageErrors: log.pageErrors.slice(0, 5), failedRequests: [...new Set(log.failed)].slice(0, 6),
        apiCalls: [...new Set(log.requests)],
      }
      if (route === '/' && vp !== 'phone-landscape') await page.screenshot({ path: path.join(OUT, `home-${vp}.png`) })
      await context.close()
    }
  }
  fs.writeFileSync(path.join(OUT, 'screens.json'), JSON.stringify(results, null, 1))
})

test('audit: click every button on the home screen (desktop and phone)', async ({ browser }) => {
  const results = {}
  for (const vp of ['desktop', 'phone']) {
    const { page, context, log } = await newPage(browser, vp)
    await page.goto('/', { waitUntil: 'load' }); await page.waitForTimeout(1500)
    const names = await page.evaluate(() => [...document.querySelectorAll('button, [role="button"], a[href]')].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height }).map((e, i) => ({ i, name: (e.getAttribute('aria-label') || e.innerText || e.getAttribute('title') || '').trim().replace(/\s+/g, ' ').slice(0, 40), tag: e.tagName.toLowerCase(), href: e.getAttribute('href') })))
    results[vp] = []
    await context.close()
    for (const b of names) {
      const ctx = await newPage(browser, vp)
      await ctx.page.goto('/', { waitUntil: 'load' }); await ctx.page.waitForTimeout(1200)
      const before = await ctx.page.evaluate(() => document.body.innerText.length + document.querySelectorAll('*').length)
      const urlBefore = ctx.page.url()
      let outcome = 'clicked'
      try {
        const handle = (await ctx.page.evaluateHandle((i) => [...document.querySelectorAll('button, [role="button"], a[href]')].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height })[i], b.i)).asElement()
        if (!handle) outcome = 'element vanished'
        else if (await handle.isDisabled().catch(() => false)) outcome = 'disabled (skipped)'
        else await handle.click({ timeout: 3000, trial: false })
      } catch (e) { outcome = 'click failed: ' + String(e.message).split('\n')[0].slice(0, 90) }
      await ctx.page.waitForTimeout(500)
      const after = await ctx.page.evaluate(() => document.body.innerText.length + document.querySelectorAll('*').length).catch(() => before)
      results[vp].push({ button: `${b.tag} "${b.name}"${b.href ? ' -> ' + b.href : ''}`, outcome, pageChanged: after !== before, navigatedTo: ctx.page.url() !== urlBefore ? new URL(ctx.page.url()).pathname : null,
        newConsoleProblems: [...new Set(ctx.log.console)].slice(0, 3), pageErrors: ctx.log.pageErrors.slice(0, 2) })
      await ctx.context.close()
    }
  }
  fs.writeFileSync(path.join(OUT, 'clicks.json'), JSON.stringify(results, null, 1))
})

test('audit: phone under Slow-4G + 4x CPU throttle, offline, and idle reload', async ({ browser }) => {
  const results = {}
  const measure = async (label, { throttle, offline = false }) => {
    const { page, context } = await newPage(browser, 'phone')
    const cdp = await context.newCDPSession(page)
    if (throttle) {
      await cdp.send('Network.enable')
      await cdp.send('Network.emulateNetworkConditions', { offline: false, downloadThroughput: (1.6 * 1024 * 1024) / 8, uploadThroughput: (750 * 1024) / 8, latency: 150 })
      await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
    }
    await page.goto('/', { waitUntil: 'load' }); await page.waitForTimeout(2500)
    const first = await page.evaluate(() => ({ ...window.__perf, cls: Math.round(window.__perf.cls * 1000) / 1000, fcp: Math.round(performance.getEntriesByName('first-contentful-paint')[0]?.startTime || 0) }))
    // interaction: type into the composer and send, timing input response and the first streamed text
    const composer = page.locator('textarea').first()
    let typing = null
    try {
      const t0 = Date.now(); await composer.click(); await composer.type('hello there', { delay: 10 }); typing = Date.now() - t0
      const s0 = Date.now(); await composer.press('Enter'); await page.getByText('Hello', { exact: true }).first().waitFor({ timeout: 8000 }); first.sendToFirstTextMs = Date.now() - s0
    } catch (e) { first.interactionError = String(e.message).split('\n')[0].slice(0, 100) }
    first.typing11CharsMs = typing
    first.interactionEventsMs = await page.evaluate(() => window.__perf.events.slice(-8))
    if (offline) {
      await context.setOffline(true)
      let state = 'loaded'
      try { await page.reload({ timeout: 8000 }); state = 'reloaded offline: ' + (await page.innerText('body')).replace(/\s+/g, ' ').slice(0, 80) } catch (e) { state = 'reload failed offline: ' + String(e.message).split('\n')[0].slice(0, 80) }
      first.offlineReload = state
    }
    results[label] = first
    await context.close()
  }
  await measure('phone, no throttle', { throttle: false })
  await measure('phone, Slow 4G + 4x CPU', { throttle: true })
  await measure('phone, offline reload', { throttle: false, offline: true })
  fs.writeFileSync(path.join(OUT, 'throttle.json'), JSON.stringify(results, null, 1))
})
