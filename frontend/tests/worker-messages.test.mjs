import test from 'node:test'
import assert from 'node:assert/strict'
import { parseWorkerMessage } from '../lib/worker-messages.ts'

const enc = (o) => new TextEncoder().encode(JSON.stringify(o))

test('worker messages: idle disconnect and transcripts are parsed, everything else is ignored', () => {
  assert.deepEqual(parseWorkerMessage(enc({ type: 'idle_disconnect' })), { kind: 'idle_disconnect' })
  assert.deepEqual(parseWorkerMessage(enc({ type: 'transcript', text: 'hi', role: 'assistant', final: true })),
    { kind: 'transcript', text: 'hi', role: 'assistant', final: true })
  assert.deepEqual(parseWorkerMessage(enc({ type: 'transcript', text: 'hey' })),
    { kind: 'transcript', text: 'hey', role: 'user', final: true })
  assert.equal(parseWorkerMessage(new TextEncoder().encode('nope')).kind, 'ignore')
  assert.equal(parseWorkerMessage(enc({ type: 'transcript' })).kind, 'ignore')
  assert.equal(parseWorkerMessage(enc({ type: 'ptt', state: 'start' })).kind, 'ignore')      // the old push-to-talk protocol is gone
})
