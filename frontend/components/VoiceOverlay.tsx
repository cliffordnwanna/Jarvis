'use client'

// Live voice, ChatGPT-style: tap Live -> this screen appears at once with an orb; the mic is already recording locally (LiveKit's pre-connect
// buffer holds what you say until the agent joins), and you just talk. Hands-free only: the controls are mute and end.
// The orb follows the agent's own published state; "Listening" and "Speaking" only show while the agent says so. If the agent has not reported
// "listening" within AGENT_READY_TIMEOUT_MS of the room connecting, the screen says "Couldn't start voice. Tap to retry" (and logs why).
import { useCallback, useEffect, useRef, useState } from 'react'
import { Mic, MicOff, X } from 'lucide-react'
import { supabase } from '@/lib/supabase'
import { parseWorkerMessage } from '@/lib/worker-messages'
import { AGENT_STATE_ATTRIBUTE, createVoiceTimer } from '@/lib/agent-state'
import { AGENT_READY_TIMEOUT_MS, AGENT_WAKING_MS, START_FAILED_MESSAGE, createPrewarmCache, notReadyReason, orbLabel, startReadyWatch, orbState, type VoicePhase } from '@/lib/voice-orb'
import { reportVoice, type VoiceReport } from '@/lib/voice-report'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'

/** Tell the server how this attempt went (fire and forget; see lib/voice-report.ts). */
async function report(r: VoiceReport) {
  try {
    const { data: { session } } = await supabase.auth.getSession()
    reportVoice(JARVIS_URL, session?.access_token, r)
  } catch {
    // never affects the call
  }
}

interface TokenData { token: string; room: string; url: string; conversation_id: string }
type TokenResult = { data: TokenData } | { error: string }

async function getRoomToken(conversationId: string | null | undefined): Promise<TokenResult> {
  const { data: { session } } = await supabase.auth.getSession()
  if (!session?.access_token) return { error: 'Please sign in again.' }
  const query = conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : ''
  const res = await fetch(`${JARVIS_URL}/voice/token${query}`, { headers: { Authorization: `Bearer ${session.access_token}` } })
  if (res.status === 429) {
    const body = await res.json().catch(() => ({}))
    return { error: typeof body.detail === 'string' ? body.detail : 'Voice limit reached for today.' }
  }
  if (!res.ok) return { error: START_FAILED_MESSAGE }
  return { data: await res.json() }
}

// ---- Prewarm: on pointer-down of the Live button (before the tap completes) fetch the token, load the client and warm DNS/TLS. Nothing joins the room. ----
interface Warm { room: any; token: TokenData }
const warmCache = createPrewarmCache<Warm>(45_000)
let tapAt = 0

export function prewarmVoice(conversationId: string | null | undefined): void {
  tapAt = performance.now()
  void (async () => {
    try {
      const [{ Room }, tokenResult] = await Promise.all([import('livekit-client'), getRoomToken(conversationId)])
      if (!('data' in tokenResult)) return
      const room = new Room({ adaptiveStream: true, dynacast: true, audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
      void room.prepareConnection(tokenResult.data.url, tokenResult.data.token).catch(() => {})
      warmCache.put(conversationId ?? '', { room, token: tokenResult.data })
    } catch {}
  })()
}

interface Props {
  conversationId: string | null
  onClose: () => void
  onTranscript: (text: string, role: 'user' | 'assistant', final: boolean) => void
}

export function VoiceOverlay({ conversationId, onClose, onTranscript }: Props) {
  const [phase, setPhase] = useState<VoicePhase>('connecting')
  const [muted, setMuted] = useState(false)
  const [agentJoined, setAgentJoined] = useState(false)
  const [agentState, setAgentState] = useState<string | undefined>()
  const [micOn, setMicOn] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [caption, setCaption] = useState<{ role: 'user' | 'assistant'; text: string } | null>(null)
  const [restart, setRestart] = useState(0)
  const [waking, setWaking] = useState(false)

  const roomRef = useRef<any>(null)
  const orbRef = useRef<HTMLDivElement>(null)
  const audioEls = useRef<HTMLMediaElement[]>([])
  const onTranscriptRef = useRef(onTranscript)
  onTranscriptRef.current = onTranscript
  const agentStateRef = useRef<string | undefined>()
  agentStateRef.current = agentState

  const teardown = useCallback(async () => {
    audioEls.current.forEach(a => { a.pause(); a.remove() }); audioEls.current = []
    const room = roomRef.current; roomRef.current = null
    try { await room?.disconnect() } catch {}
  }, [])

  useEffect(() => {
    let cancelled = false
    let stopReadyWatch: (() => void) | null = null
    let stopWakingWatch: (() => void) | null = null
    const seen: { joined: boolean; state: string | undefined } = { joined: false, state: undefined }   // what the agent has told us, for the start-up check
    const timer = createVoiceTimer()
    if (tapAt) timer.mark('tap')                          // pointer-down time when the Live button prewarmed; otherwise the overlay's mount
    setPhase('connecting'); setWaking(false); setError(null); setNotice(null); setMuted(false); setAgentJoined(false); setAgentState(undefined); setMicOn(false)
    requestAnimationFrame(() => { timer.forceMark('orbVisible'); ;(window as any).__voiceTimings = timer.report() })

    const startedAt = performance.now()
    let roomName: string | undefined
    let reportedListening = false
    const noteAgentState = (state: string | undefined) => {
      seen.joined = true; seen.state = state
      setAgentJoined(true); setAgentState(state)
      if (state === 'listening' && !reportedListening) {
        reportedListening = true
        void report({ outcome: 'listening', seconds_to_listening: (performance.now() - startedAt) / 1000, room: roomName })
      }
    }

    ;(async () => {
      const key = conversationId ?? ''
      const warm = restart > 0 ? undefined : warmCache.take(key)       // a retry always starts from a fresh token and room
      if (restart > 0) warmCache.clear()
      try {
        const lk = await import('livekit-client')
        const { Room, RoomEvent, Track } = lk
        const room: any = warm?.room ?? new Room({ adaptiveStream: true, dynacast: true, audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
        roomRef.current = room
        timer.mark(warm ? 'warmRoomReused' : 'coldRoom')

        room.on(RoomEvent.TrackSubscribed, (track: any) => {
          if (cancelled || track.kind !== Track.Kind.Audio) return
          const el = track.attach(); audioEls.current.push(el); document.body.appendChild(el); el.play().catch(() => {})
        })
        room.on(RoomEvent.ParticipantConnected, () => { if (!cancelled) { seen.joined = true; setAgentJoined(true); timer.mark('agentJoined') } })
        room.on(RoomEvent.ParticipantAttributesChanged, (changed: Record<string, string>, p: any) => {
          if (cancelled || p === room.localParticipant || !(AGENT_STATE_ATTRIBUTE in changed)) return
          noteAgentState(changed[AGENT_STATE_ATTRIBUTE])
          if (changed[AGENT_STATE_ATTRIBUTE] === 'speaking') timer.forceMark('agentSpeaking')
          ;(window as any).__voiceTimings = timer.report()
        })
        room.on(RoomEvent.DataReceived, (data: Uint8Array) => {
          if (cancelled) return
          const msg = parseWorkerMessage(data)
          if (msg.kind === 'transcript') {
            setCaption({ role: msg.role, text: msg.text })
            onTranscriptRef.current(msg.text, msg.role, msg.final)
          } else if (msg.kind === 'idle_disconnect') {
            setNotice('Voice ended after 60 s without activity. Tap the orb to talk again.')
            setPhase('ended')
            void teardown()
          }
        })
        room.on(RoomEvent.Disconnected, () => { if (!cancelled) setPhase(p => (p === 'live' ? 'ended' : p)) })

        // Microphone and connection start together. The pre-connect buffer keeps what is said until the agent joins (the agent side buffers up to 3 s of connection time).
        const tokenP: Promise<TokenResult> = warm ? Promise.resolve({ data: warm.token }) : getRoomToken(conversationId)
        const micP = room.localParticipant.setMicrophoneEnabled(true, undefined, { preConnectBuffer: true }).then(() => { if (!cancelled) { setMicOn(true); timer.mark('micOn') } })
        const connectP = tokenP.then(async (r) => {
          timer.mark('token')
          if (!('data' in r)) throw new Error(r.error)
          roomName = r.data.room
          try { await room.connect(r.data.url, r.data.token) } catch { throw new Error(START_FAILED_MESSAGE) }
          timer.mark('roomConnected')
        })
        await Promise.all([micP, connectP])
        if (cancelled) { await teardown(); return }

        // An agent that was already in the room (a reconnect) will not send an "attributes changed" event for what it already said: read it now.
        for (const p of room.remoteParticipants.values() as Iterable<any>) {
          seen.joined = true
          const state = p?.attributes?.[AGENT_STATE_ATTRIBUTE]
          if (state) noteAgentState(state); else setAgentJoined(true)
        }

        setPhase('live')
        ;(window as any).__voiceTimings = timer.report()
        console.info('[voice-timing]', JSON.stringify(timer.report()))

        // Start-up check: no "listening" from the agent within the limit means it is not coming (not deployed, crashed, or asleep and not waking).
        if (notReadyReason({ agentJoined: seen.joined, agentState: seen.state }) !== null) {
          stopWakingWatch = startReadyWatch(seen, () => { if (!cancelled) { setWaking(true); void report({ outcome: 'waking_shown', room: roomName }) } }, AGENT_WAKING_MS)
          stopReadyWatch = startReadyWatch(seen, async (reason) => {
            if (cancelled) return
            void report({ outcome: 'retry_shown', reason, room: roomName })
            console.warn('[voice] start failed:', JSON.stringify({ reason, agentJoined: seen.joined, agentState: seen.state ?? null, afterMs: AGENT_READY_TIMEOUT_MS, timings: timer.report() }))
            ;(window as any).__voiceStartFailure = reason
            await teardown()
            setError(START_FAILED_MESSAGE)
            setPhase('error')
          })
        }
      } catch (err: any) {
        if (cancelled) return
        await teardown()
        const denied = /permission|denied|NotAllowed/i.test(String(err?.name || err?.message))
        void report({ outcome: 'failed', reason: denied ? 'microphone_blocked' : 'connect_failed', room: roomName })
        console.warn('[voice] start failed:', JSON.stringify({ reason: denied ? 'microphone_blocked' : 'connect_failed', message: String(err?.message || err).slice(0, 200) }))
        setError(denied ? 'Microphone access is blocked. Allow it in your browser or phone settings, then tap the orb.' : (err?.message || START_FAILED_MESSAGE))
        setPhase('error')
      }
    })()

    return () => { cancelled = true; stopReadyWatch?.(); stopWakingWatch?.(); void teardown() }
  }, [conversationId, restart, teardown])

  // The orb's size follows the real audio level of whoever is talking (the agent while it speaks, you while you talk). No state, no re-render.
  useEffect(() => {
    let raf = 0
    let level = 0
    const tick = () => {
      const room = roomRef.current
      let target = 0
      if (room) {
        const remote = [...room.remoteParticipants.values()][0] as any
        target = agentStateRef.current === 'speaking' ? (remote?.audioLevel ?? 0) : (room.localParticipant?.audioLevel ?? 0)
      }
      level += (target - level) * 0.25
      if (orbRef.current) orbRef.current.style.transform = `scale(${1 + Math.min(level, 1) * 0.35})`
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [])

  const state = orbState({ phase, muted, agentJoined, agentState })
  const label = orbLabel(state, { micOn, waking })

  const toggleMute = async () => {
    const room = roomRef.current
    if (!room || phase !== 'live') return
    const next = !muted
    setMuted(next)
    try { await room.localParticipant.setMicrophoneEnabled(!next) } catch { setMuted(!next) }
  }
  const close = async () => { await teardown(); onClose() }
  const orbTap = () => { if (phase === 'ended' || phase === 'error') setRestart(n => n + 1) }

  return (
    <div role="dialog" aria-modal="true" aria-label="Live voice conversation"
      className="fixed inset-0 z-50 flex flex-col items-center bg-jarvis-bg px-6 pt-[max(24px,env(safe-area-inset-top))] pb-[max(24px,env(safe-area-inset-bottom))]">
      <div className="flex w-full max-w-md items-center justify-between">
        <span className="text-xs text-jarvis-muted" aria-live="polite">{label}</span>
      </div>

      <div className="flex flex-1 flex-col items-center justify-center gap-8">
        <div onClick={orbTap} className="flex h-56 w-56 items-center justify-center" role={phase === 'error' || phase === 'ended' ? 'button' : undefined}
          aria-label={phase === 'error' || phase === 'ended' ? 'Try voice again' : undefined} style={{ touchAction: 'none' }}>
          <div ref={orbRef} className="orb" data-state={state} />
        </div>
        <p className="min-h-[3rem] max-w-md text-center text-sm text-jarvis-muted" aria-live="polite">
          {error ?? notice ?? caption?.text ?? ''}
        </p>
      </div>

      <div className="flex items-center gap-6">
        <button onClick={toggleMute} disabled={phase !== 'live'} aria-pressed={muted} aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
          className="flex h-14 w-14 items-center justify-center rounded-full border border-jarvis-border bg-jarvis-surface text-jarvis-text disabled:opacity-40">
          {muted ? <MicOff size={22} /> : <Mic size={22} />}
        </button>
        <button onClick={() => void close()} aria-label="End voice conversation"
          className="flex h-14 w-14 items-center justify-center rounded-full bg-jarvis-danger-strong text-white hover:bg-jarvis-danger">
          <X size={24} />
        </button>
      </div>
    </div>
  )
}
