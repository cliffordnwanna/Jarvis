'use client'

// Live voice, ChatGPT-style: tap Live -> this screen appears at once with an orb; the mic is already recording locally (LiveKit's pre-connect
// buffer holds what you say until the agent joins), and you just talk. Controls: mute and close. Push-to-talk is a setting for noisy places.
// The orb follows the agent's own published state; "Speaking" only shows while the agent says it is speaking.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Mic, MicOff, X } from 'lucide-react'
import { supabase } from '@/lib/supabase'
import { PushToTalk, parseWorkerMessage, pttMessage, pushToTalkEnabled } from '@/lib/push-to-talk'
import { AGENT_STATE_ATTRIBUTE, createVoiceTimer } from '@/lib/agent-state'
import { createPrewarmCache, orbLabel, orbState, type VoicePhase } from '@/lib/voice-orb'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'
const PTT_AVAILABLE = pushToTalkEnabled(process.env.NEXT_PUBLIC_VOICE_PTT)   // the setting is offered only when the flag is on
const PTT_KEY = 'jarvis_voice_ptt'
const RELEASE_TAIL_MS = 250

interface TokenData { token: string; room: string; url: string; conversation_id: string }
type TokenResult = { data: TokenData } | { error: string }

function pttPreferred(): boolean {
  try { return PTT_AVAILABLE && localStorage.getItem(PTT_KEY) === '1' } catch { return false }
}

async function getRoomToken(conversationId: string | null | undefined, ptt: boolean): Promise<TokenResult> {
  const { data: { session } } = await supabase.auth.getSession()
  if (!session?.access_token) return { error: 'Please sign in again.' }
  const query: string[] = []
  if (conversationId) query.push(`conversation_id=${encodeURIComponent(conversationId)}`)
  if (ptt) query.push('ptt=true')
  const res = await fetch(`${JARVIS_URL}/voice/token${query.length ? `?${query.join('&')}` : ''}`, { headers: { Authorization: `Bearer ${session.access_token}` } })
  if (res.status === 429) {
    const body = await res.json().catch(() => ({}))
    return { error: typeof body.detail === 'string' ? body.detail : 'Voice limit reached for today.' }
  }
  if (!res.ok) return { error: 'Could not start voice.' }
  return { data: await res.json() }
}

// ---- Prewarm: on pointer-down of the Live button (before the tap completes) fetch the token, load the client and warm DNS/TLS. Nothing joins the room. ----
interface Warm { room: any; token: TokenData; ptt: boolean }
const warmCache = createPrewarmCache<Warm>(45_000)
let tapAt = 0

export function prewarmVoice(conversationId: string | null | undefined): void {
  tapAt = performance.now()
  const ptt = pttPreferred()
  void (async () => {
    try {
      const [{ Room }, tokenResult] = await Promise.all([import('livekit-client'), getRoomToken(conversationId, ptt)])
      if (!('data' in tokenResult)) return
      const room = new Room({ adaptiveStream: true, dynacast: true, audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })
      void room.prepareConnection(tokenResult.data.url, tokenResult.data.token).catch(() => {})
      warmCache.put(`${conversationId ?? ''}:${ptt}`, { room, token: tokenResult.data, ptt })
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
  const [ptt, setPtt] = useState(pttPreferred())
  const [holding, setHolding] = useState(false)
  const [restart, setRestart] = useState(0)

  const roomRef = useRef<any>(null)
  const orbRef = useRef<HTMLDivElement>(null)
  const pttRef = useRef<PushToTalk | null>(null)
  const tailTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const audioEls = useRef<HTMLMediaElement[]>([])
  const onTranscriptRef = useRef(onTranscript)
  onTranscriptRef.current = onTranscript
  const agentStateRef = useRef<string | undefined>()
  agentStateRef.current = agentState

  const teardown = useCallback(async () => {
    pttRef.current?.abort(); pttRef.current = null
    if (tailTimer.current) { clearTimeout(tailTimer.current); tailTimer.current = null }
    audioEls.current.forEach(a => { a.pause(); a.remove() }); audioEls.current = []
    const room = roomRef.current; roomRef.current = null
    try { await room?.disconnect() } catch {}
  }, [])

  useEffect(() => {
    let cancelled = false
    const timer = createVoiceTimer()
    if (tapAt) timer.mark('tap')                          // pointer-down time when the Live button prewarmed; otherwise the overlay's mount
    setPhase('connecting'); setError(null); setNotice(null); setMuted(false); setAgentJoined(false); setAgentState(undefined); setMicOn(false)
    requestAnimationFrame(() => { timer.forceMark('orbVisible'); ;(window as any).__voiceTimings = timer.report() })

    ;(async () => {
      const usePtt = pttPreferred()
      const key = `${conversationId ?? ''}:${usePtt}`
      const warm = warmCache.take(key)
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
        room.on(RoomEvent.ParticipantConnected, () => { if (!cancelled) { setAgentJoined(true); timer.mark('agentJoined') } })
        room.on(RoomEvent.ParticipantAttributesChanged, (changed: Record<string, string>, p: any) => {
          if (cancelled || p === room.localParticipant || !(AGENT_STATE_ATTRIBUTE in changed)) return
          setAgentJoined(true)
          setAgentState(changed[AGENT_STATE_ATTRIBUTE])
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
        const tokenP: Promise<TokenResult> = warm ? Promise.resolve({ data: warm.token }) : getRoomToken(conversationId, usePtt)
        const micP = usePtt ? Promise.resolve() : room.localParticipant.setMicrophoneEnabled(true, undefined, { preConnectBuffer: true }).then(() => { if (!cancelled) { setMicOn(true); timer.mark('micOn') } })
        const connectP = tokenP.then(async (r) => {
          timer.mark('token')
          if (!('data' in r)) throw new Error(r.error)
          await room.connect(r.data.url, r.data.token)
          timer.mark('roomConnected')
        })
        await Promise.all([micP, connectP])
        if (cancelled) { await teardown(); return }
        if ([...room.remoteParticipants.values()].length) setAgentJoined(true)

        if (usePtt) {
          const send = (state: 'start' | 'end') => room.localParticipant.publishData(pttMessage(state), { reliable: true }).catch(() => {})
          pttRef.current = new PushToTalk({
            onStart: () => {
              if (tailTimer.current) { clearTimeout(tailTimer.current); tailTimer.current = null; send('end') }
              void room.localParticipant.setMicrophoneEnabled(true); send('start'); setHolding(true); setMicOn(true)
            },
            onEnd: () => {
              setHolding(false)
              tailTimer.current = setTimeout(() => { tailTimer.current = null; send('end'); void room.localParticipant.setMicrophoneEnabled(false); setMicOn(false) }, RELEASE_TAIL_MS)
            },
          })
        }
        setPhase('live')
        ;(window as any).__voiceTimings = timer.report()
        console.info('[voice-timing]', JSON.stringify(timer.report()))
      } catch (err: any) {
        if (cancelled) return
        await teardown()
        const denied = /permission|denied|NotAllowed/i.test(String(err?.name || err?.message))
        setError(denied ? 'Microphone access is blocked. Allow it in your browser or phone settings, then tap the orb.' : (err?.message || 'Could not connect.'))
        setPhase('error')
      }
    })()

    return () => { cancelled = true; void teardown() }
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
  const label = orbLabel(state, { ptt, micOn })

  const toggleMute = async () => {
    const room = roomRef.current
    if (!room || phase !== 'live') return
    const next = !muted
    setMuted(next)
    try { await room.localParticipant.setMicrophoneEnabled(!next) } catch { setMuted(!next) }
  }
  const togglePtt = () => {
    const next = !ptt
    try { localStorage.setItem(PTT_KEY, next ? '1' : '0') } catch {}
    setPtt(next); setRestart(n => n + 1)             // the worker reads the mode from the token, so the session restarts
  }
  const close = async () => { await teardown(); onClose() }
  const orbTap = () => { if (phase === 'ended' || phase === 'error') setRestart(n => n + 1) }

  return (
    <div role="dialog" aria-modal="true" aria-label="Live voice conversation"
      className="fixed inset-0 z-50 flex flex-col items-center bg-jarvis-bg px-6 pt-[max(24px,env(safe-area-inset-top))] pb-[max(24px,env(safe-area-inset-bottom))]">
      <div className="flex w-full max-w-md items-center justify-between">
        <span className="text-xs text-jarvis-muted" aria-live="polite">{label}</span>
        {PTT_AVAILABLE && (
          <button onClick={togglePtt} aria-pressed={ptt} className="min-h-[44px] rounded-lg px-3 text-xs text-jarvis-muted hover:text-jarvis-text">
            Push to talk: {ptt ? 'on' : 'off'}
          </button>
        )}
      </div>

      <div className="flex flex-1 flex-col items-center justify-center gap-8">
        <div onClick={orbTap} className="flex h-56 w-56 items-center justify-center" style={{ touchAction: 'none' }}
          {...(ptt && phase === 'live' ? {
            onPointerDown: (e: React.PointerEvent) => { (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId); pttRef.current?.press() },
            onPointerUp: () => pttRef.current?.release(),
            onPointerCancel: () => pttRef.current?.abort(),
          } : {})}>
          <div ref={orbRef} className="orb" data-state={state} data-holding={holding} />
        </div>
        <p className="min-h-[3rem] max-w-md text-center text-sm text-jarvis-muted" aria-live="polite">
          {error ?? notice ?? caption?.text ?? ''}
        </p>
      </div>

      <div className="flex items-center gap-6">
        <button onClick={toggleMute} disabled={phase !== 'live' || ptt} aria-pressed={muted} aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
          className="flex h-14 w-14 items-center justify-center rounded-full border border-jarvis-border bg-jarvis-surface text-jarvis-text disabled:opacity-40">
          {muted ? <MicOff size={22} /> : <Mic size={22} />}
        </button>
        <button onClick={() => void close()} aria-label="End voice conversation"
          className="flex h-14 w-14 items-center justify-center rounded-full bg-red-600 text-white hover:bg-red-500">
          <X size={24} />
        </button>
      </div>
    </div>
  )
}
