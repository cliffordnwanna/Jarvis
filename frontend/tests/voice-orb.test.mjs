import test from 'node:test'
import assert from 'node:assert/strict'
import { orbState, orbLabel, createPrewarmCache } from '../lib/voice-orb.ts'

const live = { phase: 'live', muted: false, agentJoined: true }

test('the orb says speaking only when the agent itself reports speaking', () => {
  assert.equal(orbState({ ...live, agentState: 'speaking' }), 'speaking')
  assert.equal(orbState({ ...live, agentState: 'listening' }), 'listening')
  assert.equal(orbState({ ...live, agentState: undefined }), 'listening')       // joined, no state yet: not speaking
  assert.equal(orbState({ ...live, agentJoined: false }), 'connecting')          // agent track subscribed or not, no agent yet
})

test('thinking, muted, connecting and the end states', () => {
  assert.equal(orbState({ ...live, agentState: 'thinking' }), 'thinking')
  assert.equal(orbState({ ...live, muted: true, agentState: 'listening' }), 'muted')
  assert.equal(orbState({ ...live, muted: true, agentState: 'speaking' }), 'speaking')   // the agent is still talking while you are muted
  assert.equal(orbState({ ...live, agentState: 'initializing' }), 'connecting')
  assert.equal(orbState({ phase: 'connecting', muted: false, agentJoined: false }), 'connecting')
  assert.equal(orbState({ phase: 'ended', muted: false, agentJoined: false }), 'ended')
  assert.equal(orbState({ phase: 'error', muted: false, agentJoined: true, agentState: 'speaking' }), 'error')
})

test('labels tell the user they can already talk while connecting', () => {
  assert.match(orbLabel('connecting', { ptt: false, micOn: true }), /start talking/)
  assert.equal(orbLabel('speaking', { ptt: false, micOn: true }), 'Speaking')
  assert.match(orbLabel('listening', { ptt: true, micOn: false }), /Hold/)
})

test('a prefetched value is used once and only while fresh', () => {
  let t = 1000
  const c = createPrewarmCache(45_000, () => t)
  c.put('thread-a', { token: 'x' })
  assert.equal(c.take('thread-b'), undefined)          // wrong conversation
  c.put('thread-a', { token: 'x' })
  assert.deepEqual(c.take('thread-a'), { token: 'x' })
  assert.equal(c.take('thread-a'), undefined)          // single use
  c.put('thread-a', { token: 'y' })
  t += 46_000
  assert.equal(c.take('thread-a'), undefined)          // stale
})
