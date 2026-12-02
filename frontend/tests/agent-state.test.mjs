import test from 'node:test'
import assert from 'node:assert/strict'
import { statusAfterAgentState, createVoiceTimer, AGENT_STATE_ATTRIBUTE } from '../lib/agent-state.ts'

test('"speaking" is shown only when the agent reports speaking', () => {
  assert.equal(statusAfterAgentState('speaking', 'connected'), 'speaking')
  assert.equal(statusAfterAgentState('speaking', 'listening'), 'speaking')       // the agent talks over an open mic: still speaking
  for (const s of ['listening', 'thinking', 'initializing', undefined, 'whatever'])
    assert.equal(statusAfterAgentState(s, 'connected'), 'connected', String(s))  // thinking or silent is NOT speaking
})

test('speaking ends when the agent stops, and other statuses are left alone', () => {
  assert.equal(statusAfterAgentState('listening', 'speaking'), 'connected')
  assert.equal(statusAfterAgentState('thinking', 'speaking'), 'connected')
  assert.equal(statusAfterAgentState('thinking', 'listening'), 'listening')      // the user is holding the mic: do not clobber it
  assert.equal(statusAfterAgentState('listening', 'error'), 'error')
})

test('a late agent event cannot revive a button that is idle, connecting or in error', () => {
  for (const s of ['idle', 'connecting', 'error']) assert.equal(statusAfterAgentState('speaking', s), s)
})

test('the attribute name is the one LiveKit documents', () => {
  assert.equal(AGENT_STATE_ATTRIBUTE, 'lk.agent.state')
})

test('voice timer reports offsets from the tap and release-to-speaking', () => {
  let t = 1000
  const timer = createVoiceTimer(() => t)
  timer.mark('tap'); t = 1400; timer.mark('connected'); t = 1450; timer.mark('micOn')
  t = 5000; timer.forceMark('release'); t = 5900; timer.mark('agentSpeaking')
  const r = timer.report()
  assert.equal(r.connected, 400); assert.equal(r.micOn, 450); assert.equal(r.releaseToAgentSpeaking, 900)
  t = 9999; timer.mark('connected')                                                // first mark wins
  assert.equal(timer.report().connected, 400)
})
