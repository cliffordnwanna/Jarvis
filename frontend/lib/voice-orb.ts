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
  if (!i.agentJoined || i.agentState === 'initializing') return 'connecting'
  return 'listening'
}

export function orbLabel(state: OrbState, opts: { ptt: boolean; micOn: boolean }): string {
  switch (state) {
    case 'connecting': return opts.micOn ? 'Getting ready. You can start talking.' : 'Getting ready…'
    case 'listening': return opts.ptt ? 'Hold the button to talk' : 'Listening'
    case 'thinking': return 'Thinking'
    case 'speaking': return 'Speaking'
    case 'muted': return 'Muted'
    case 'ended': return 'Voice ended'
    case 'error': return 'Could not connect'
  }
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
