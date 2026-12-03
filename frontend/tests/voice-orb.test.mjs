import test from 'node:test'
import assert from 'node:assert/strict'
import { orbState, orbLabel, createPrewarmCache, notReadyReason, startReadyWatch, AGENT_READY_TIMEOUT_MS, AGENT_WAKING_MS, START_FAILED_MESSAGE } from '../lib/voice-orb.ts'

const live = { phase: 'live', muted: false, agentJoined: true }

test('the orb says speaking or listening only when the agent itself reports it', () => {
  assert.equal(orbState({ ...live, agentState: 'speaking' }), 'speaking')
  assert.equal(orbState({ ...live, agentState: 'listening' }), 'listening')
  assert.equal(orbState({ ...live, agentState: undefined }), 'connecting')       // joined, no state yet: not listening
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
  assert.match(orbLabel('connecting', { micOn: true }), /start talking/)
  assert.equal(orbLabel('speaking', { micOn: true }), 'Speaking')
  assert.equal(orbLabel('listening', { micOn: true }), 'Listening')
  assert.equal(orbLabel('error', { micOn: false }), "Couldn't start voice")
})

test('the start-up wait: "Waking up…" at 8 s, retry at 25 s; the failure reason says whether the agent ever joined', () => {
  assert.equal(AGENT_WAKING_MS, 8_000)
  assert.equal(AGENT_READY_TIMEOUT_MS, 25_000)
  assert.equal(orbLabel('connecting', { micOn: true, waking: true }), 'Waking up…')
  assert.match(orbLabel('connecting', { micOn: true, waking: false }), /start talking/)
  assert.equal(START_FAILED_MESSAGE, "Couldn't start voice. Tap to retry")
  assert.equal(notReadyReason({ agentJoined: false }), 'agent_never_joined')
  assert.equal(notReadyReason({ agentJoined: true, agentState: 'initializing' }), 'agent_not_listening')
  assert.equal(notReadyReason({ agentJoined: true }), 'agent_not_listening')
  assert.equal(notReadyReason({ agentJoined: true, agentState: 'listening' }), null)
  assert.equal(notReadyReason({ agentJoined: true, agentState: 'speaking' }), null)
})

test('the ready watch fires once after its delay unless the agent reported listening or it was cancelled', () => {
  const run = (setup) => {
    const jobs = []; const fails = []
    const seen = { joined: false, state: undefined }
    const cancel = startReadyWatch(seen, (r) => fails.push(r), 10_000, (fn, ms) => { jobs.push({ fn, ms }); return jobs.length - 1 }, () => {})
    setup({ seen, cancel })
    jobs[0].fn(); jobs[0].fn()                                  // the timer firing twice must still report once
    return { fails, ms: jobs[0].ms }
  }
  assert.deepEqual(run(() => {}), { fails: ['agent_never_joined'], ms: 10_000 })
  assert.deepEqual(run(({ seen }) => { seen.joined = true; seen.state = 'initializing' }).fails, ['agent_not_listening'])
  assert.deepEqual(run(({ seen }) => { seen.joined = true; seen.state = 'listening' }).fails, [])   // it came up in time
  assert.deepEqual(run(({ cancel }) => cancel()).fails, [])                                           // the screen was closed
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
