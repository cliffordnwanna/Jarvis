// Dictation controller: tap to record, tap to stop, the text comes back for the composer.
// Pure logic with injected dependencies (microphone capture and the network call), so it is unit-tested with node and the real
// MediaRecorder / fetch live only in components/DictationButton.tsx.
//
// Privacy rules encoded here:
//  - nothing is captured until start() is called by a user tap;
//  - cancel() (tab hidden, unmount, error) stops the microphone and DISCARDS the audio;
//  - audio is only ever held in memory, then handed to `transcribe`, then dropped.

export type DictationPhase = 'idle' | 'recording' | 'transcribing'

export interface Capture {
  stop: () => Promise<{ blob: Blob; mimeType: string }>
  cancel: () => void
}

export interface DictationDeps {
  startCapture: () => Promise<Capture>
  transcribe: (blob: Blob, mimeType: string) => Promise<string>
  prewarm?: () => void
  now?: () => number
  setTimer?: (fn: () => void, ms: number) => unknown
  clearTimer?: (id: unknown) => void
}

export interface DictationEvents {
  onPhase: (phase: DictationPhase) => void
  onText: (text: string) => void
  onError: (message: string) => void
}

export const DICTATION_MAX_MS = 90_000      // matches the server's 90 s limit
export const DICTATION_MIN_MS = 400         // anything shorter is an accidental tap

export function flagOn(value: string | undefined): boolean {
  return value === '1' || value === 'true'
}

// First container the browser can record: Chrome/Firefox/Android give webm or ogg, Safari gives mp4.
export function pickMimeType(isTypeSupported: (type: string) => boolean): string {
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus']
  return candidates.find(type => isTypeSupported(type)) ?? ''
}

export function formatElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`
}

export class Dictation {
  phase: DictationPhase = 'idle'
  private capture: Capture | null = null
  private startedAt = 0
  private generation = 0
  private timer: unknown = null
  private deps: DictationDeps
  private events: DictationEvents

  constructor(deps: DictationDeps, events: DictationEvents) {
    this.deps = deps
    this.events = events
  }

  private now(): number { return (this.deps.now ?? Date.now)() }

  private setPhase(phase: DictationPhase): void {
    this.phase = phase
    this.events.onPhase(phase)
  }

  private clearTimer(): void {
    if (this.timer !== null) {
      (this.deps.clearTimer ?? ((id: unknown) => clearTimeout(id as ReturnType<typeof setTimeout>)))(this.timer)
      this.timer = null
    }
  }

  async start(): Promise<void> {
    if (this.phase !== 'idle') return
    const generation = ++this.generation
    this.setPhase('recording')
    this.deps.prewarm?.()                       // wake the API now so it is warm by the time recording stops
    try {
      const capture = await this.deps.startCapture()
      if (generation !== this.generation) { capture.cancel(); return }   // cancelled while the permission prompt was open
      this.capture = capture
      this.startedAt = this.now()
      this.timer = (this.deps.setTimer ?? ((fn: () => void, ms: number) => setTimeout(fn, ms)))(() => { void this.stop() }, DICTATION_MAX_MS)
    } catch {
      if (generation !== this.generation) return
      this.capture = null
      this.setPhase('idle')
      this.events.onError('Microphone unavailable. Check the browser permission.')
    }
  }

  async stop(): Promise<void> {
    if (this.phase !== 'recording' || !this.capture) return
    const generation = this.generation
    const capture = this.capture
    const heldMs = this.now() - this.startedAt
    this.capture = null
    this.clearTimer()
    this.setPhase('transcribing')
    try {
      const { blob, mimeType } = await capture.stop()
      if (generation !== this.generation) return
      if (heldMs < DICTATION_MIN_MS || blob.size === 0) {
        this.setPhase('idle')
        this.events.onError('That was too short. Tap, speak, then tap again.')
        return
      }
      const text = (await this.deps.transcribe(blob, mimeType)).trim()
      if (generation !== this.generation) return
      this.setPhase('idle')
      if (text) this.events.onText(text)
      else this.events.onError('No speech was detected.')
    } catch {
      if (generation !== this.generation) return
      this.setPhase('idle')
      this.events.onError('Transcription failed. Please try again.')
    }
  }

  // Tab hidden, component unmounted, account switch: stop the microphone and drop everything.
  cancel(): void {
    this.generation++
    this.clearTimer()
    this.capture?.cancel()
    this.capture = null
    if (this.phase !== 'idle') this.setPhase('idle')
  }
}
