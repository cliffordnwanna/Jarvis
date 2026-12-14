'use client'

import { useEffect, useRef, useState } from 'react'
import { Mic, Square, Loader2 } from 'lucide-react'
import { Dictation, DictationPhase, formatElapsed, pickMimeType } from '@/lib/dictation'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'

interface Props {
  getToken: () => Promise<string | null>
  onText: (text: string) => void
  onError: (message: string) => void
  disabled?: boolean
  inline?: boolean   // drawn inside the message box instead of as its own filled button
}

// Tap to record, tap to stop. Nothing is recorded until the user taps, the microphone is released on stop / tab hidden / unmount,
// and the audio is only kept in memory long enough to upload it.
export function DictationButton({ getToken, onText, onError, disabled, inline }: Props) {
  const [phase, setPhase] = useState<DictationPhase>('idle')
  const [elapsed, setElapsed] = useState(0)
  const controller = useRef<Dictation | null>(null)
  const latest = useRef({ getToken, onText, onError })
  latest.current = { getToken, onText, onError }

  if (!controller.current && typeof window !== 'undefined') {
    controller.current = new Dictation(
      {
        startCapture: async () => {
          const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
          const mimeType = pickMimeType(t => typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported(t))
          const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
          const chunks: Blob[] = []
          recorder.ondataavailable = e => { if (e.data.size > 0) chunks.push(e.data) }
          const release = () => stream.getTracks().forEach(track => track.stop())
          recorder.start()
          return {
            stop: () => new Promise(resolve => {
              recorder.onstop = () => {
                release()
                const type = recorder.mimeType || mimeType || 'audio/webm'
                resolve({ blob: new Blob(chunks, { type }), mimeType: type })
              }
              if (recorder.state !== 'inactive') recorder.stop(); else { release(); resolve({ blob: new Blob([]), mimeType }) }
            }),
            cancel: () => { recorder.ondataavailable = null; recorder.onstop = null; try { if (recorder.state !== 'inactive') recorder.stop() } catch {} release() },
          }
        },
        transcribe: async (blob, mimeType) => {
          const token = await latest.current.getToken()
          if (!token) throw new Error('not signed in')
          const res = await fetch(`${JARVIS_URL}/transcribe`, {
            method: 'POST',
            headers: { Authorization: `Bearer ${token}`, 'Content-Type': mimeType },
            body: blob,
          })
          if (!res.ok) throw new Error(`transcribe ${res.status}`)
          const data = await res.json()
          return typeof data.text === 'string' ? data.text : ''
        },
        // Fire and forget: the API can take ~10 s to wake from a cold start, so wake it while the user is still speaking.
        prewarm: () => { void fetch(`${JARVIS_URL}/health`, { mode: 'no-cors', cache: 'no-store' }).catch(() => {}) },
      },
      {
        onPhase: setPhase,
        onText: text => latest.current.onText(text),
        onError: message => latest.current.onError(message),
      },
    )
  }

  // Live elapsed timer while recording.
  useEffect(() => {
    if (phase !== 'recording') { setElapsed(0); return }
    const startedAt = Date.now()
    const id = setInterval(() => setElapsed(Date.now() - startedAt), 250)
    return () => clearInterval(id)
  }, [phase])

  // Privacy: leaving the tab or the page ends the recording and discards it.
  useEffect(() => {
    const hidden = () => { if (document.hidden) controller.current?.cancel() }
    document.addEventListener('visibilitychange', hidden)
    return () => { document.removeEventListener('visibilitychange', hidden); controller.current?.cancel() }
  }, [])

  const busy = phase === 'transcribing'
  const recording = phase === 'recording'
  return (
    <button
      type="button"
      onClick={() => { if (recording) void controller.current?.stop(); else if (phase === 'idle') void controller.current?.start() }}
      disabled={disabled || busy}
      aria-label={recording ? 'Stop recording' : busy ? 'Transcribing' : 'Dictate a message'}
      title={recording ? 'Tap to stop' : 'Dictate (tap, speak, tap)'}
      className={`h-11 min-w-[44px] justify-center px-2 rounded-xl transition-colors shrink-0 flex items-center gap-2 disabled:opacity-40 ${
        recording ? 'bg-jarvis-danger-strong text-white animate-pulse'
          : inline ? 'text-jarvis-muted hover:text-jarvis-link'                     // sits inside the text box: no fill of its own
          : 'bg-jarvis-border hover:bg-jarvis-accent/20 text-jarvis-muted hover:text-jarvis-link'
      }`}
    >
      {busy ? <Loader2 size={18} className="animate-spin" /> : recording ? <Square size={16} /> : <Mic size={18} />}
      {recording && <span className="text-xs tabular-nums">{formatElapsed(elapsed)}</span>}
    </button>
  )
}
