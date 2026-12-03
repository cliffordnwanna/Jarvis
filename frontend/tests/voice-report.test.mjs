import test from 'node:test'
import assert from 'node:assert/strict'
import { buildVoiceReport, reportVoice } from '../lib/voice-report.ts'

test('the report carries only known fields, trimmed to the server limits, with the build id', () => {
  const body = buildVoiceReport({ outcome: 'listening', seconds_to_listening: 14.26, reason: 'x'.repeat(300), room: 'r'.repeat(300), transcript: 'never sent' }, 'abcdef1')
  assert.deepEqual(Object.keys(body).sort(), ['build', 'outcome', 'reason', 'room', 'seconds_to_listening'])
  assert.equal(body.seconds_to_listening, 14.3)
  assert.equal(body.reason.length, 120)
  assert.equal(body.room.length, 120)
  assert.equal(body.build, 'abcdef1')
})

test('missing or invalid numbers and empty reasons are left out', () => {
  assert.deepEqual(buildVoiceReport({ outcome: 'waking_shown' }, 'dev'), { outcome: 'waking_shown', build: 'dev' })
  assert.deepEqual(buildVoiceReport({ outcome: 'failed', seconds_to_listening: NaN, reason: '' }, 'dev'), { outcome: 'failed', build: 'dev' })
  assert.deepEqual(buildVoiceReport({ outcome: 'failed', seconds_to_listening: -3 }, 'dev'), { outcome: 'failed', build: 'dev' })
})

test('reporting does nothing without a sign-in and never throws when the network fails', async () => {
  let calls = 0
  const real = globalThis.fetch
  globalThis.fetch = () => { calls += 1; return Promise.reject(new Error('offline')) }
  try {
    reportVoice('https://x.invalid', undefined, { outcome: 'listening' })
    assert.equal(calls, 0)
    reportVoice('https://x.invalid', 'token', { outcome: 'listening' })
    await new Promise((r) => setTimeout(r, 5))
    assert.equal(calls, 1)
  } finally {
    globalThis.fetch = real
  }
})
