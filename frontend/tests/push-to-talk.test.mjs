import test from 'node:test'
import assert from 'node:assert/strict'
import { PushToTalk, parseWorkerMessage, pttMessage, pushToTalkEnabled } from '../lib/push-to-talk.ts'

function setup(tapMs = 250) {
  const calls = []
  let t = 1000
  const ptt = new PushToTalk({ onStart: () => calls.push('start'), onEnd: () => calls.push('end') }, tapMs, () => t)
  return { ptt, calls, advance: (ms) => { t += ms } }
}

test('hold then release: one start, one end', () => {
  const { ptt, calls, advance } = setup()
  ptt.press(); advance(900); ptt.release()
  assert.deepEqual(calls, ['start', 'end'])
  assert.equal(ptt.phase, 'idle')
})

test('key repeat does not start twice', () => {
  const { ptt, calls, advance } = setup()
  ptt.press(); ptt.press(); ptt.press(); advance(600); ptt.release()
  assert.deepEqual(calls, ['start', 'end'])
})

test('quick tap locks; next press ends the turn', () => {
  const { ptt, calls, advance } = setup()
  ptt.press(); advance(100); ptt.release()
  assert.equal(ptt.phase, 'locked')
  assert.deepEqual(calls, ['start'])
  advance(3000); ptt.press()
  assert.deepEqual(calls, ['start', 'end'])
  assert.equal(ptt.phase, 'idle')
})

test('release without press, and double release, are ignored', () => {
  const { ptt, calls, advance } = setup()
  ptt.release()
  ptt.press(); advance(500); ptt.release(); ptt.release()
  assert.deepEqual(calls, ['start', 'end'])
})

test('abort (lost pointer, blur, disconnect) never leaves the mic open', () => {
  const a = setup(); a.ptt.press(); a.ptt.abort()
  assert.deepEqual(a.calls, ['start', 'end'])
  const b = setup(); b.ptt.press(); b.advance(50); b.ptt.release(); b.ptt.abort()   // locked, then page closes
  assert.deepEqual(b.calls, ['start', 'end'])
  const c = setup(); c.ptt.abort()
  assert.deepEqual(c.calls, [])
})

test('messages: ptt payload shape and worker message parsing', () => {
  assert.deepEqual(JSON.parse(new TextDecoder().decode(pttMessage('end'))), { type: 'ptt', state: 'end' })
  const enc = (o) => new TextEncoder().encode(JSON.stringify(o))
  assert.deepEqual(parseWorkerMessage(enc({ type: 'idle_disconnect' })), { kind: 'idle_disconnect' })
  assert.deepEqual(parseWorkerMessage(enc({ type: 'transcript', text: 'hi', role: 'assistant', final: true })),
    { kind: 'transcript', text: 'hi', role: 'assistant', final: true })
  assert.equal(parseWorkerMessage(new TextEncoder().encode('nope')).kind, 'ignore')
  assert.equal(parseWorkerMessage(enc({ type: 'transcript' })).kind, 'ignore')
})

test('feature flag is off unless explicitly on', () => {
  assert.equal(pushToTalkEnabled(undefined), false)
  assert.equal(pushToTalkEnabled('0'), false)
  assert.equal(pushToTalkEnabled('1'), true)
})
