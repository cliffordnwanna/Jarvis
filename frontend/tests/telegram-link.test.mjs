import test from 'node:test'
import assert from 'node:assert/strict'
import { countdown, parseLinkCode, parseLinkStatus, secondsLeft } from '../lib/telegram-link.ts'

const now = Date.parse('2026-12-14T10:00:00Z')

test('status: only a well-formed answer counts; anything else is "not offered"', () => {
  assert.deepEqual(parseLinkStatus({ linked: true, linked_at: '2026-12-14T09:00:00Z', bot_username: 'jarvis_bot' }),
    { linked: true, linkedAt: '2026-12-14T09:00:00Z', bot: 'jarvis_bot' })
  assert.deepEqual(parseLinkStatus({ linked: false, linked_at: null, bot_username: null }), { linked: false, linkedAt: null, bot: null })
  for (const bad of [{}, null, 'x', { linked: 'yes' }]) assert.equal(parseLinkStatus(bad), null)
})

test('a code needs the 8-character alphabet and a valid expiry; the deep link must point at t.me', () => {
  const good = { code: 'ABCD2345', expires_at: '2026-12-14T10:10:00Z', bot_username: 'jarvis_bot', deep_link: 'https://t.me/jarvis_bot?start=ABCD2345' }
  assert.deepEqual(parseLinkCode(good), { code: 'ABCD2345', expiresAt: Date.parse(good.expires_at), bot: 'jarvis_bot', deepLink: good.deep_link })
  assert.equal(parseLinkCode({ ...good, deep_link: 'https://evil.example/?start=ABCD2345' }).deepLink, null)
  assert.equal(parseLinkCode({ ...good, deep_link: null }).deepLink, null)
  for (const code of ['abcd2345', 'ABCD234', 'ABCD23450', 'ABCD1O45']) assert.equal(parseLinkCode({ ...good, code }), null, code)
  assert.equal(parseLinkCode({ ...good, expires_at: 'soon' }), null)
})

test('countdown reads m:ss and stops at 0:00', () => {
  const expiresAt = now + 10 * 60000
  assert.equal(secondsLeft(expiresAt, now), 600)
  assert.equal(countdown(600), '10:00')
  assert.equal(countdown(secondsLeft(expiresAt, now + 61500)), '8:59')
  assert.equal(countdown(9), '0:09')
  assert.equal(secondsLeft(expiresAt, expiresAt + 5000), 0)
  assert.equal(countdown(-3), '0:00')
})
