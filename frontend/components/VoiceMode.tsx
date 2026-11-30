'use client'

import { useEffect, useRef, useState, useCallback } from 'react'
import { Mic, PhoneOff, Loader2 } from 'lucide-react'
import { supabase } from '@/lib/supabase'
import { PushToTalk, parseWorkerMessage, pttMessage, pushToTalkEnabled } from '@/lib/push-to-talk'

interface VoiceModeProps {
  onTranscript?: (text: string, role: 'user' | 'assistant', final: boolean) => void
  // The active text-chat conversation id (Phase 0's jarvis_thread_id).
  // Passed through so voice persists turns to the SAME conversation
  // instead of a separate one -- voice is another interface to the same
  // JARVIS, not a disconnected system.
  conversationId?: string | null
}

type VoiceStatus = 'idle' | 'connecting' | 'connected' | 'listening' | 'speaking' | 'error'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'
// Push-to-talk: off unless NEXT_PUBLIC_VOICE_PTT=1. Off = the previous open-microphone behaviour, unchanged.
const PTT = pushToTalkEnabled(process.env.NEXT_PUBLIC_VOICE_PTT)
// Keep the mic open briefly after release so the last syllable is not clipped, then tell the worker the turn ended.
const RELEASE_TAIL_MS = 250

async function getRoomToken(
  conversationId?: string | null,
  ptt: boolean = false
): Promise<{ token: string; room: string; url: string; conversation_id: string } | null> {
  const { data: { session } } = await supabase.auth.getSession()
  if (!session?.access_token) return null

  const query: string[] = []
  if (conversationId) query.push(`conversation_id=${encodeURIComponent(conversationId)}`)
  if (ptt) query.push('ptt=true')   // the worker reads this from the token, so page and worker always agree
  const params = query.length ? `?${query.join('&')}` : ''
  const res = await fetch(`${JARVIS_URL}/voice/token${params}`, {
    headers: { Authorization: `Bearer ${session.access_token}` },
  })
  if (!res.ok) return null
  return res.json()
}

export function VoiceMode({ onTranscript, conversationId }: VoiceModeProps) {
  const [status, setStatus] = useState<VoiceStatus>('idle')
  const [error, setError] = useState<string | null>(null)
  const roomRef = useRef<any>(null)
  const generation = useRef(0)
  const audioElements = useRef<HTMLMediaElement[]>([])
  const pttRef = useRef<PushToTalk | null>(null)
  const tailTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const connect = useCallback(async () => {
    const attempt = ++generation.current
    const isCurrent = () => attempt === generation.current
    setStatus('connecting')
    setError(null)
    setNotice(null)

    try {
      const { Room, RoomEvent, Track } = await import('livekit-client')

      const tokenData = await getRoomToken(conversationId, PTT)
      if (!isCurrent()) return
      if (!tokenData) throw new Error('Failed to get room token')

      const room = new Room({
        adaptiveStream: true,
        dynacast: true,
      })
      roomRef.current = room

      room.on(RoomEvent.TrackSubscribed, (track: any) => {
        if (!isCurrent()) return
        if (track.kind === Track.Kind.Audio) {
          setStatus('speaking')
          const audio = track.attach()
          audioElements.current.push(audio)
          document.body.appendChild(audio)
          audio.play().catch(console.error)
          track.on('ended', () => setStatus('connected'))
        }
      })

      room.on(RoomEvent.DataReceived, (data: Uint8Array) => {
        if (!isCurrent()) return
        try {
          const msg = parseWorkerMessage(data)
          if (msg.kind === 'transcript' && onTranscript) {
            onTranscript(msg.text, msg.role, msg.final)
          } else if (msg.kind === 'idle_disconnect') {
            setNotice('Voice ended after 60 s without activity')
            void disconnectRef.current?.(true)
          }
        } catch {}
      })

      room.on(RoomEvent.Disconnected, () => {
        if (isCurrent()) setStatus('idle')
      })

      await room.connect(tokenData.url, tokenData.token)
      if (!isCurrent()) { await room.disconnect(); return }
      if (PTT) {
        // Muted until the button is held: nothing is sent or transcribed in between.
        const send = (state: 'start' | 'end') =>
          room.localParticipant.publishData(pttMessage(state), { reliable: true }).catch(console.error)
        pttRef.current = new PushToTalk({
          onStart: () => {
            if (tailTimer.current) { clearTimeout(tailTimer.current); tailTimer.current = null; send('end') }
            void room.localParticipant.setMicrophoneEnabled(true)
            send('start')
            setStatus('listening')
          },
          onEnd: () => {
            tailTimer.current = setTimeout(() => {
              tailTimer.current = null
              send('end')
              void room.localParticipant.setMicrophoneEnabled(false)
              setStatus('connected')
            }, RELEASE_TAIL_MS)
          },
        })
      } else {
        await room.localParticipant.setMicrophoneEnabled(true)
      }
      if (isCurrent()) setStatus('connected')
    } catch (err: any) {
      if (!isCurrent()) return
      await roomRef.current?.disconnect()
      roomRef.current = null
      setError(err.message || 'Connection failed')
      setStatus('error')
    }
  }, [onTranscript, conversationId])

  const disconnectRef = useRef<((keepNotice?: boolean) => Promise<void>) | null>(null)
  const disconnect = useCallback(async (keepNotice: boolean = false) => {
    generation.current += 1
    pttRef.current?.abort()
    if (tailTimer.current) { clearTimeout(tailTimer.current); tailTimer.current = null }
    pttRef.current = null
    const room = roomRef.current
    roomRef.current = null
    audioElements.current.forEach(audio => { audio.pause(); audio.remove() })
    audioElements.current = []
    if (room) await room.disconnect()
    setStatus('idle')
    setError(null)
    if (keepNotice !== true) setNotice(null)
  }, [])
  disconnectRef.current = disconnect

  // Space = hold-to-talk (not while typing in a field). Window blur ends an open turn so the mic is never left live.
  useEffect(() => {
    if (!PTT) return
    const typing = (t: EventTarget | null) => {
      const el = t as HTMLElement | null
      return !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)
    }
    const down = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || e.repeat || typing(e.target) || !pttRef.current) return
      e.preventDefault(); pttRef.current.press()
    }
    const up = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || typing(e.target) || !pttRef.current) return
      e.preventDefault(); pttRef.current.release()
    }
    const blur = () => pttRef.current?.abort()
    window.addEventListener('keydown', down)
    window.addEventListener('keyup', up)
    window.addEventListener('blur', blur)
    return () => {
      window.removeEventListener('keydown', down)
      window.removeEventListener('keyup', up)
      window.removeEventListener('blur', blur)
    }
  }, [])

  useEffect(() => {
    return () => { disconnect() }
  }, [disconnect])

  const statusConfig: Record<VoiceStatus, { color: string; label: string; pulse: boolean }> = {
    idle:       { color: 'bg-gray-700 hover:bg-gray-600', label: 'Talk to JARVIS', pulse: false },
    connecting: { color: 'bg-yellow-700', label: 'Connecting...', pulse: false },
    connected:  PTT
      ? { color: 'bg-green-700', label: 'Mic off — hold to talk (or hold Space)', pulse: false }
      : { color: 'bg-green-700', label: 'Connected — speak now', pulse: true },
    listening:  { color: 'bg-red-600', label: PTT ? 'Mic LIVE — release to send' : 'Listening...', pulse: true },
    speaking:   { color: 'bg-blue-600', label: 'JARVIS speaking...', pulse: true },
    error:      { color: 'bg-red-800', label: 'Error — tap to retry', pulse: false },
  }

  const cfg = statusConfig[status]
  const isActive = status !== 'idle' && status !== 'error'

  return (
    <div className="flex flex-col items-center gap-3">
      <div className="relative flex items-center justify-center w-16 h-16">
        {cfg.pulse && (
          <div className={`absolute inset-0 rounded-full animate-ping opacity-20 ${cfg.color}`} />
        )}
        {status === 'connecting' && (
          <div className="absolute inset-0 rounded-full border-2 border-yellow-500/40 border-t-yellow-400 animate-spin" />
        )}
        <button
          onClick={PTT && isActive ? undefined : (isActive ? () => disconnect() : connect)}
          onPointerDown={PTT && isActive ? (e) => { e.currentTarget.setPointerCapture(e.pointerId); pttRef.current?.press() } : undefined}
          onPointerUp={PTT && isActive ? () => pttRef.current?.release() : undefined}
          onPointerCancel={PTT && isActive ? () => pttRef.current?.abort() : undefined}
          onLostPointerCapture={PTT && isActive ? () => pttRef.current?.abort() : undefined}
          onKeyDown={PTT && isActive ? (e) => { if (e.code === 'Space') e.preventDefault() } : undefined}
          style={PTT && isActive ? { touchAction: 'none', userSelect: 'none' } : undefined}
          disabled={status === 'connecting'}
          className={`relative z-10 w-12 h-12 rounded-full flex items-center justify-center
                      transition-all ${cfg.color} disabled:opacity-50 disabled:cursor-wait`}
        >
          {status === 'connecting' ? (
            <Loader2 size={18} className="text-white animate-spin" />
          ) : isActive ? (
            PTT ? <Mic size={18} className="text-white" /> : <PhoneOff size={16} className="text-white" />
          ) : (
            <Mic size={18} className="text-white" />
          )}
        </button>
      </div>

      <p className="text-xs text-gray-400" aria-live="polite">{cfg.label}</p>

      {PTT && isActive && (
        <button onClick={() => disconnect()} className="text-xs text-gray-500 underline hover:text-gray-300">
          End voice
        </button>
      )}

      {notice && <p className="text-xs text-yellow-400 text-center max-w-[200px]">{notice}</p>}

      {error && (
        <p className="text-xs text-red-400 text-center max-w-[160px]">{error}</p>
      )}
    </div>
  )
}
