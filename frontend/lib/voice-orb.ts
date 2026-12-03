// Pure logic for the Live voice screen (orb). No DOM, no LiveKit: unit-tested with node.

export type VoicePhase = 'connecting' | 'live' | 'ended' | 'error'
export type OrbState = 'connecting' | 'listening' | 'thinking' | 'speaking' | 'muted' | 'ended' | 'error'

export interface OrbInput {
  phase: VoicePhase
  muted: boolean
  agentJoined: boolean          // the agent participant is in the room
  agentState?: string           // lk.agent.state: initializing | listening | thinking | speaking
}

/** What the orb shows. "speaking" is only ever the agent's own state, never a guess from a subscribed track. */
export function orbState(i: OrbInput): OrbState {
  if (i.phase === 'error') return 'error'
  if (i.phase === 'ended') return 'ended'
  if (i.phase === 'connecting') return 'connecting'
  if (i.agentState === 'speaking') return 'speaking'
  if (i.agentState === 'thinking') return 'thinking'
  if (i.muted) return 'muted'
  if (!i.agentJoined || i.agentState !== 'listening') return 'connecting'     // "Listening" only when the agent itself says so
  return 'listening'
}

export function orbLabel(state: OrbState, opts: { micOn: boolean; waking?: boolean }): string {
  switch (state) {
    case 'connecting': return opts.waking ? 'Waking up…' : opts.micOn ? 'Getting ready. You can start talking.' : 'Getting ready…'
    case 'listening': return 'Listening'
    case 'thinking': return 'Thinking'
    case 'speaking': return 'Speaking'
    case 'muted': return 'Muted'
    case 'ended': return 'Voice ended'
    case 'error': return "Couldn't start voice"
  }
}

/** A Build-plan worker that has scaled to zero needs 10-20 s to start. After AGENT_WAKING_MS without "listening" the screen says "Waking up…";
 *  after AGENT_READY_TIMEOUT_MS (counted from the room connecting) it gives up and offers a retry. */
export const AGENT_WAKING_MS = 8_000
export const AGENT_READY_TIMEOUT_MS = 25_000
export const START_FAILED_MESSAGE = "Couldn't start voice. Tap to retry"

export type NotReadyReason = 'agent_never_joined' | 'agent_not_listening'

/** Why the agent was not ready in time (logged, never shown): it never joined the room, or it joined and never reported listening. */
export function notReadyReason(i: { agentJoined: boolean; agentState?: string }): NotReadyReason | null {
  if (i.agentState === 'listening' || i.agentState === 'thinking' || i.agentState === 'speaking') return null
  return i.agentJoined ? 'agent_not_listening' : 'agent_never_joined'
}

/** Calls onFail(reason) once, ms from now, unless the agent has reported ready by then (read through `seen` at that moment) or cancel() ran first. */
export function startReadyWatch(
  seen: { joined: boolean; state: string | undefined },
  onFail: (reason: NotReadyReason) => void,
  ms: number = AGENT_READY_TIMEOUT_MS,
  schedule: (fn: () => void, ms: number) => unknown = (fn, t) => setTimeout(fn, t),
  unschedule: (handle: unknown) => void = (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
): () => void {
  let done = false
  const handle = schedule(() => {
    if (done) return
    done = true
    const reason = notReadyReason({ agentJoined: seen.joined, agentState: seen.state })
    if (reason) onFail(reason)
  }, ms)
  return () => { done = true; unschedule(handle) }
}

/** A value kept briefly so a tap can use what pointer-down already fetched. take() returns it once, and only while fresh. */
export function createPrewarmCache<T>(ttlMs: number, now: () => number = () => Date.now()) {
  let entry: { key: string; value: T; at: number } | null = null
  return {
    put(key: string, value: T) { entry = { key, value, at: now() } },
    take(key: string): T | undefined {
      const e = entry
      entry = null
      if (!e || e.key !== key || now() - e.at > ttlMs) return undefined
      return e.value
    },
    clear() { entry = null },
  }
}

/** Daily voice minutes left, for the cap notice. */
export function minutesLabel(seconds: number): string {
  const m = Math.floor(seconds / 60)
  const s = Math.round(seconds % 60)
  return m > 0 ? `${m} min ${s} s` : `${s} s`
}
