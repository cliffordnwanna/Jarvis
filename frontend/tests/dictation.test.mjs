import test from 'node:test'
import assert from 'node:assert/strict'
import { Dictation, pickMimeType, formatElapsed, flagOn, DICTATION_MAX_MS } from '../lib/dictation.ts'

function harness({ bytes = 5000, transcript = ' hello world ', startFails = false, transcribeFails = false } = {}) {
  const log = { phases: [], texts: [], errors: [], cancelled: 0, stopped: 0, prewarmed: 0, transcribed: [] }
  let t = 10_000
  const timers = []
  const deps = {
    startCapture: async () => {
      if (startFails) throw new Error('denied')
      return {
        stop: async () => { log.stopped++; return { blob: new Blob([new Uint8Array(bytes)]), mimeType: 'audio/webm' } },
        cancel: () => { log.cancelled++ },
      }
    },
    transcribe: async (blob, mime) => { log.transcribed.push([blob.size, mime]); if (transcribeFails) throw new Error('x'); return transcript },
    prewarm: () => { log.prewarmed++ },
    now: () => t,
    setTimer: (fn, ms) => { timers.push({ fn, ms }); return timers.length },
    clearTimer: () => {},
  }
  const d = new Dictation(deps, {
    onPhase: (p) => log.phases.push(p), onText: (x) => log.texts.push(x), onError: (e) => log.errors.push(e),
  })
  return { d, log, timers, advance: (ms) => { t += ms } }
}

test('tap, speak, tap: text comes back trimmed and the API is prewarmed on the first tap', async () => {
  const { d, log, advance } = harness()
  await d.start(); advance(3000); await d.stop()
  assert.deepEqual(log.texts, ['hello world'])
  assert.deepEqual(log.phases, ['recording', 'transcribing', 'idle'])
  assert.equal(log.prewarmed, 1)
  assert.deepEqual(log.transcribed, [[5000, 'audio/webm']])
  assert.equal(d.phase, 'idle')
})

test('an accidental tap (under 0.4 s) sends nothing', async () => {
  const { d, log, advance } = harness()
  await d.start(); advance(150); await d.stop()
  assert.deepEqual(log.transcribed, [])
  assert.equal(log.texts.length, 0)
  assert.equal(log.errors.length, 1)
})

test('empty audio and empty transcript are reported, not sent as blank text', async () => {
  const a = harness({ bytes: 0 }); await a.d.start(); a.advance(2000); await a.d.stop()
  assert.deepEqual(a.log.transcribed, []); assert.equal(a.log.errors.length, 1)
  const b = harness({ transcript: '   ' }); await b.d.start(); b.advance(2000); await b.d.stop()
  assert.equal(b.log.texts.length, 0); assert.match(b.log.errors[0], /No speech/)
})

test('auto-stops at the 90 s limit', async () => {
  const { d, log, timers, advance } = harness()
  await d.start()
  assert.equal(timers[0].ms, DICTATION_MAX_MS)
  advance(DICTATION_MAX_MS); timers[0].fn()
  await new Promise(r => setTimeout(r, 0))
  assert.deepEqual(log.texts, ['hello world'])
})

test('cancel (tab hidden / unmount) stops the microphone and discards the audio', async () => {
  const { d, log, advance } = harness()
  await d.start(); advance(5000); d.cancel()
  assert.equal(log.cancelled, 1)
  assert.equal(d.phase, 'idle')
  await d.stop()                                   // a late stop does nothing
  assert.deepEqual(log.transcribed, [])
  assert.equal(log.texts.length, 0)
})

test('cancel while transcribing drops the late result', async () => {
  const { d, log, advance } = harness()
  await d.start(); advance(3000)
  const pending = d.stop(); d.cancel(); await pending
  assert.equal(log.texts.length, 0)
})

test('permission denied and transcription failure both end idle with a message', async () => {
  const a = harness({ startFails: true }); await a.d.start()
  assert.equal(a.d.phase, 'idle'); assert.match(a.log.errors[0], /Microphone/)
  const b = harness({ transcribeFails: true }); await b.d.start(); b.advance(2000); await b.d.stop()
  assert.equal(b.d.phase, 'idle'); assert.match(b.log.errors[0], /failed/)
})

test('a second tap while busy is ignored', async () => {
  const { d, log } = harness()
  await d.start(); await d.start()
  assert.deepEqual(log.phases, ['recording'])
})

test('mime selection prefers webm, falls back to mp4 (Safari), else empty', () => {
  assert.equal(pickMimeType(() => true), 'audio/webm;codecs=opus')
  assert.equal(pickMimeType(t => t === 'audio/mp4'), 'audio/mp4')
  assert.equal(pickMimeType(() => false), '')
})

test('helpers: elapsed format and flags', () => {
  assert.equal(formatElapsed(0), '0:00'); assert.equal(formatElapsed(65_000), '1:05')
  assert.equal(flagOn(undefined), false); assert.equal(flagOn('0'), false); assert.equal(flagOn('1'), true)
})
