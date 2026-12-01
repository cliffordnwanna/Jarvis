'use client'

import { useEffect, useRef, useState } from 'react'
import { Volume2, Square, Loader2 } from 'lucide-react'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'

// Only one reply is read at a time: starting another stops the first.
let stopCurrent: (() => void) | null = null

interface Props {
  text: string
  getToken: () => Promise<string | null>
  onError: (message: string) => void
}

// Text-to-speech on demand. Nothing is played or generated until the user taps, so there is no cost for replies never read aloud.
export function ReadAloudButton({ text, getToken, onError }: Props) {
  const [state, setState] = useState<'idle' | 'loading' | 'playing'>('idle')
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const urlRef = useRef<string | null>(null)
  const requestId = useRef(0)

  const stop = () => {
    requestId.current++
    audioRef.current?.pause()
    audioRef.current = null
    if (urlRef.current) { URL.revokeObjectURL(urlRef.current); urlRef.current = null }
    if (stopCurrent === stop) stopCurrent = null
    setState('idle')
  }

  useEffect(() => () => { requestId.current++; audioRef.current?.pause(); if (urlRef.current) URL.revokeObjectURL(urlRef.current) }, [])

  const play = async () => {
    stopCurrent?.()
    const mine = ++requestId.current
    stopCurrent = stop
    setState('loading')
    try {
      const token = await getToken()
      if (!token) throw new Error('not signed in')
      const res = await fetch(`${JARVIS_URL}/speak`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ text }),
      })
      if (!res.ok) throw new Error(`speak ${res.status}`)
      const blob = await res.blob()
      if (mine !== requestId.current) return          // stopped or replaced while downloading
      const url = URL.createObjectURL(blob)
      urlRef.current = url
      const audio = new Audio(url)
      audioRef.current = audio
      audio.onended = () => stop()
      audio.onerror = () => { onError('Could not play the audio.'); stop() }
      await audio.play()
      if (mine === requestId.current) setState('playing')
    } catch {
      if (mine === requestId.current) { onError('Read aloud failed. Please try again.'); stop() }
    }
  }

  return (
    <button
      type="button"
      onClick={() => (state === 'idle' ? void play() : stop())}
      aria-label={state === 'idle' ? 'Read this reply aloud' : 'Stop reading'}
      title={state === 'idle' ? 'Read aloud' : 'Stop'}
      className="mt-1 p-1 rounded-lg text-jarvis-muted hover:text-jarvis-accent transition-colors"
    >
      {state === 'loading' ? <Loader2 size={14} className="animate-spin" /> : state === 'playing' ? <Square size={14} /> : <Volume2 size={14} />}
    </button>
  )
}
