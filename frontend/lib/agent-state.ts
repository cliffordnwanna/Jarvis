// Maps the voice agent's own published state (the `lk.agent.state` participant attribute: initializing | listening | thinking | speaking)
// onto the button status. Pure logic, unit-tested with node.
//
// Why: the button used to show "JARVIS speaking..." the moment the agent's audio TRACK was subscribed, which happens when the agent joins the room,
// not when it talks, so it said "speaking" while the agent was still thinking (or silent). The agent itself knows when it is speaking.

export const AGENT_STATE_ATTRIBUTE = 'lk.agent.state'

export type VoiceStatus = 'idle' | 'connecting' | 'connected' | 'listening' | 'speaking' | 'error'

/** The next button status after the agent reports `agentState`. `current` is what the button shows now. */
export function statusAfterAgentState(agentState: string | undefined, current: VoiceStatus): VoiceStatus {
  if (agentState === 'speaking') return current === 'idle' || current === 'error' || current === 'connecting' ? current : 'speaking'
  // Any other agent state (listening, thinking, initializing, unknown): stop showing "speaking"; leave every other status alone.
  return current === 'speaking' ? 'connected' : current
}

/** Marks for measuring voice latency in the browser console and `window.__voiceTimings` (no behaviour change). */
export function createVoiceTimer(now: () => number = () => performance.now()) {
  const marks: Record<string, number> = {}
  const t0 = () => marks.tap ?? 0
  return {
    mark(name: string) { if (!(name in marks)) marks[name] = now() },
    forceMark(name: string) { marks[name] = now() },
    /** Milliseconds from the tap to each mark, plus release->speaking when both exist. */
    report() {
      const out: Record<string, number> = {}
      for (const [k, v] of Object.entries(marks)) out[k] = Math.round(v - t0())
      const speaking = marks.lastAgentSpeaking ?? marks.agentSpeaking     // the latest time the agent started speaking
      if (marks.release != null && speaking != null && speaking >= marks.release) {
        out.releaseToAgentSpeaking = Math.round(speaking - marks.release)
      }
      return out
    },
  }
}
