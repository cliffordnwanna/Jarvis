import { test, expect } from '@playwright/test'

const A = '00000000-0000-4000-8000-000000000001'
const B = '00000000-0000-4000-8000-000000000002'
const aThread = '10000000-0000-4000-8000-000000000001'
const bThread = '10000000-0000-4000-8000-000000000002'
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

async function changeSession(page, nextSession, event = 'SIGNED_IN') {
  await page.evaluate(({ key, nextSession, event }) => {
    if (nextSession) localStorage.setItem(key, JSON.stringify(nextSession))
    else localStorage.removeItem(key)
    const channel = new BroadcastChannel(key)
    channel.postMessage({ event, session: nextSession })
    channel.close()
  }, { key: authKey, nextSession, event })
}

async function setup(page) {
  const sent = []
  const unexpected = []
  await page.addInitScript(({ key, initial, A, B, aThread, bThread }) => {
    if (!sessionStorage.getItem('fixture-initialized')) {
      localStorage.setItem(key, JSON.stringify(initial))
      localStorage.setItem(`jarvis_thread_id:${A}`, aThread)
      localStorage.setItem(`jarvis_thread_id:${B}`, bThread)
      localStorage.setItem('jarvis_thread_id', aThread)
      sessionStorage.setItem('fixture-initialized', 'true')
    }
  }, { key: authKey, initial: session(A), A, B, aThread, bThread })
  await page.route('**/*', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin === 'http://127.0.0.1:3107') return route.continue()
    if (url.origin !== 'https://phase1-api.invalid') {
      unexpected.push(url.origin)
      return route.abort()
    }
    const token = request.headers().authorization?.slice(7)
    const userId = token ? JSON.parse(Buffer.from(token.split('.')[1], 'base64url')).sub : null
    const id = userId === A ? aThread : bThread
    const headers = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }
    const respond = (data, status = 200) => route.fulfill({ status, headers, json: data })
    if (request.method() === 'OPTIONS') return respond({})
    if (url.pathname === '/users/profile') return respond({ display_name: userId === A ? 'Account A' : 'Account B' })
    if (url.pathname === '/conversations') return respond([{ id, title: `Thread ${userId === A ? 'A' : 'B'}` }])
    if (url.pathname === `/conversations/${id}`) return respond({ id })
    if (url.pathname === `/conversations/${id}/messages`) return respond({ messages: [{ role: 'assistant', content: `Private history ${userId === A ? 'A' : 'B'}` }] })
    if (url.pathname.startsWith('/conversations/')) return respond({ detail: 'Record not found' }, 404)
    if (url.pathname === '/context/update') return respond({ status: 'ok' })
    if (url.pathname === '/world-state') return respond({ temporal: {}, location: {}, environment: {} })
    if (url.pathname === '/nudges') return respond([])
    if (url.pathname === '/reminders') return respond([])
    if (url.pathname === '/agent') {
      sent.push({ userId, ...request.postDataJSON() })
      return route.fulfill({ headers, contentType: 'text/event-stream', body: 'data: {"content":"Hello"}\n\ndata: {"content":" "}\n\ndata: {"content":"world"}\n\ndata: {"memory_status":"failed"}\n\ndata: [DONE]\n\n' })
    }
    unexpected.push(url.pathname)
    return route.abort()
  })
  await page.goto('/')
  await expect(page.getByText('Private history A', { exact: true })).toBeVisible()
  return { sent, unexpected }
}

test('mounted chat switches accounts, restores only owned history and reports memory failures', async ({ page }) => {
  const { sent, unexpected } = await setup(page)
  await changeSession(page, session(B))
  await expect(page.getByText('Private history B', { exact: true })).toBeVisible()
  await expect(page.getByText('Private history A', { exact: true })).toHaveCount(0)
  await page.evaluate(() => {
    const fetch = window.fetch.bind(window)
    window.fetch = async (...args) => {
      const response = await fetch(...args)
      if (!String(args[0]).endsWith('/agent')) return response
      const bytes = new Uint8Array(await response.arrayBuffer())
      return new Response(new ReadableStream({
        start(controller) {
          for (let offset = 0; offset < bytes.length; offset += 3) controller.enqueue(bytes.slice(offset, offset + 3))
          controller.close()
        },
      }), { headers: response.headers })
    }
  })
  await page.locator('textarea').fill('synthetic request')
  await page.locator('textarea').press('Enter')
  await expect(page.getByText('Hello world', { exact: true })).toBeVisible()
  await expect(page.getByRole('alert').filter({ hasText: 'long-term memory storage failed' })).toBeVisible()
  expect(sent).toEqual([{ userId: B, thread_id: bThread, messages: [{ role: 'user', content: 'synthetic request' }] }])
  await changeSession(page, session(B), 'TOKEN_REFRESHED')
  await expect(page.getByText('Hello world', { exact: true })).toBeVisible()
  await page.reload()
  await expect(page.getByText('Private history B', { exact: true })).toBeVisible()
  expect(unexpected).toEqual([])
})

test('late history from the previous account cannot repopulate the current chat', async ({ page }) => {
  const { unexpected } = await setup(page)
  let release
  let started
  const pending = new Promise((resolve) => { started = resolve })
  const responseGate = new Promise((resolve) => { release = resolve })
  await page.route(`**/conversations/${aThread}/messages`, async (route) => {
    started()
    await responseGate
    await route.fulfill({ headers: { 'access-control-allow-origin': '*' }, json: { messages: [{ role: 'assistant', content: 'Late private A history' }] } })
  })
  // On desktop the conversation list is a column that is open by default; on a phone it is a drawer opened from the header.
  if (!(await page.getByRole('button', { name: /Thread A/ }).isVisible())) await page.getByTitle('Conversations', { exact: true }).click()
  await page.getByRole('button', { name: /Thread A/ }).click()
  await pending
  await changeSession(page, session(B))
  await expect(page.getByText('Private history B', { exact: true })).toBeVisible()
  const delivered = page.waitForResponse(`**/conversations/${aThread}/messages`)
  release()
  await delivered
  await expect(page.getByText('Private history B', { exact: true })).toBeVisible()
  await expect(page.getByText('Late private A history', { exact: true })).toHaveCount(0)
  expect(unexpected).toEqual([])
})

test('logout clears the mounted chat and foreign legacy thread is not adopted on next sign-in', async ({ page }) => {
  const { sent, unexpected } = await setup(page)
  await changeSession(page, null, 'SIGNED_OUT')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByText('Private history A', { exact: true })).toHaveCount(0)
  await page.evaluate((key) => localStorage.removeItem(key), `jarvis_thread_id:${B}`)
  await changeSession(page, session(B))
  await page.goto('/')
  await expect(page.getByText(/Account B\./)).toBeVisible()
  await page.locator('textarea').fill('fresh B turn')
  await page.locator('textarea').press('Enter')
  await expect(page.getByText('Hello world', { exact: true })).toBeVisible()
  expect(sent[0].userId).toBe(B)
  expect(sent[0].thread_id).not.toBe(aThread)
  expect(sent[0].thread_id).toMatch(/^[0-9a-f-]{36}$/)
  expect(unexpected).toEqual([])
})
