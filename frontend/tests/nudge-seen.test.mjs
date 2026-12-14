import test from 'node:test'
import assert from 'node:assert/strict'
import { loadSeen, rememberSeen, unseenCount, SEEN_CAP } from '../lib/nudge-seen.ts'

function memoryStorage() {
  const m = new Map()
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), m }
}

test('the badge counts nudges neither seen on the server (app or Telegram) nor seen on this device', () => {
  const nudges = [{ id: 'a', seen: false }, { id: 'b', seen: true }, { id: 'c' }, { id: 'd', seen: false }]
  assert.equal(unseenCount(nudges, new Set()), 3)
  assert.equal(unseenCount(nudges, new Set(['a', 'c'])), 1)
  assert.equal(unseenCount(nudges, new Set(['a', 'c', 'd'])), 0)
  assert.equal(unseenCount(undefined, new Set()), 0)
})

test('seen ids are kept per account on this device, capped, and survive a bad stored value', () => {
  const s = memoryStorage()
  assert.deepEqual([...loadSeen(s, 'u1')], [])
  rememberSeen(s, 'u1', ['a', 'b'])
  assert.deepEqual([...loadSeen(s, 'u1')].sort(), ['a', 'b'])
  assert.deepEqual([...loadSeen(s, 'u2')], [], 'another account sees nothing of u1')
  const many = Array.from({ length: SEEN_CAP + 50 }, (_, i) => `n${i}`)
  rememberSeen(s, 'u1', many)
  const kept = loadSeen(s, 'u1')
  assert.equal(kept.size, SEEN_CAP)
  assert.ok(kept.has(`n${SEEN_CAP + 49}`), 'the newest are kept')
  s.setItem('jarvis_seen_nudges:u3', 'not json')
  assert.deepEqual([...loadSeen(s, 'u3')], [])
  assert.deepEqual([...loadSeen(null, 'u1')], [], 'no storage (private mode) is not an error')
})
