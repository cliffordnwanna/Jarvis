// Messages the voice worker sends to the page over the LiveKit data channel. Pure logic (no DOM, no LiveKit) so it is unit-tested with node.
// Voice is hands-free only: the page sends nothing back (push-to-talk was removed).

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
