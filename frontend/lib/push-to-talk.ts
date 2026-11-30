// Push-to-talk state machine. Pure logic (no DOM, no LiveKit) so it is unit-tested with node.
//   hold the button/Space  -> talking; release -> turn ends
//   a quick tap (< tapMs)  -> "locked": keeps talking hands-free until the next press (accessibility)
// Every start is paired with exactly one end, whatever order the browser delivers events in.

export type PttPhase = 'idle' | 'holding' | 'locked'

export interface PttHandlers {
  onStart: () => void
  onEnd: () => void
}

export class PushToTalk {
  phase: PttPhase = 'idle'
  private pressedAt = 0
  private handlers: PttHandlers
  private tapMs: number
  private now: () => number

  constructor(handlers: PttHandlers, tapMs = 250, now: () => number = () => Date.now()) {
    this.handlers = handlers
    this.tapMs = tapMs
    this.now = now
  }

  press(): void {
    if (this.phase === 'holding') return            // key repeat / second pointer
    if (this.phase === 'locked') {                  // pressing while locked ends the turn
      this.phase = 'idle'
      this.handlers.onEnd()
      return
    }
    this.phase = 'holding'
    this.pressedAt = this.now()
    this.handlers.onStart()
  }

  release(): void {
    if (this.phase !== 'holding') return            // release without a matching press is ignored
    if (this.now() - this.pressedAt < this.tapMs) {
      this.phase = 'locked'
      return
    }
    this.phase = 'idle'
    this.handlers.onEnd()
  }

  // Window blur, lost pointer, disconnect: end whatever is open so the mic is never left live.
  abort(): void {
    if (this.phase === 'idle') return
    this.phase = 'idle'
    this.handlers.onEnd()
  }
}

export function pttMessage(state: 'start' | 'end' | 'cancel'): Uint8Array {
  return new TextEncoder().encode(JSON.stringify({ type: 'ptt', state }))
}

export type WorkerMessage =
  | { kind: 'transcript'; text: string; role: 'user' | 'assistant'; final: boolean }
  | { kind: 'idle_disconnect' }
  | { kind: 'ignore' }

export function parseWorkerMessage(data: Uint8Array): WorkerMessage {
  try {
    const msg = JSON.parse(new TextDecoder().decode(data))
    if (msg && msg.type === 'idle_disconnect') return { kind: 'idle_disconnect' }
    if (msg && msg.type === 'transcript' && typeof msg.text === 'string') {
      return { kind: 'transcript', text: msg.text, role: msg.role === 'assistant' ? 'assistant' : 'user', final: msg.final !== false }
    }
  } catch {
    // not JSON: ignore
  }
  return { kind: 'ignore' }
}

export function pushToTalkEnabled(flag: string | undefined): boolean {
  return flag === '1' || flag === 'true'
}
