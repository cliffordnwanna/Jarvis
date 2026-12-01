'use client'

import { useEffect, useRef, useState } from 'react'
import { Volume2, Square, Loader2 } from 'lucide-react'
import { splitForSpeech } from '@/lib/speech-chunks'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'

// Only one reply is read at a time: starting another stops the first.
let stopCurrent: (() => void) | null = null

interface Props {
  text: string
  getToken: () => Promise<string | null>
  onError: (message: string) => void
}

// Text-to-speech on demand. Nothing is requested or played until the user taps, so there is no cost for replies never read aloud.
// The reply is read in pieces: the first is short, so sound starts after one short synthesis, and the next piece is fetched while
// the current one plays.
export function ReadAloudButton({ text, getToken, onError }: Props) {
  const [state, setState] = useState<'idle' | 'loading' | 'playing'>('idle')
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const urls = useRef<string[]>([])
  const requestId = useRef(0)

  const cleanup = () => {
    audioRef.current?.pause()
    audioRef.current = null
    urls.current.forEach(url => URL.revokeObjectURL(url))
    urls.current = []
  }

  const stop = () => {
    requestId.current++
    cleanup()
    if (stopCurrent === stop) stopCurrent = null
    setState('idle')
  }

  useEffect(() => () => { requestId.current++; cleanup() }, [])

  const play = async () => {
    stopCurrent?.()
    const mine = ++requestId.current
    stopCurrent = stop
    const pieces = splitForSpeech(text)
    if (pieces.length === 0) { stop(); return }
    setState('loading')
    try {
      const token = await getToken()
      if (!token) throw new Error('not signed in')
      const fetchPiece = async (piece: string): Promise<string> => {
        const res = await fetch(`${JARVIS_URL}/speak`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
          body: JSON.stringify({ text: piece }),
        })
        if (!res.ok) throw new Error(`speak ${res.status}`)
        const url = URL.createObjectURL(await res.blob())
        urls.current.push(url)
        return url
      }
      let upcoming = fetchPiece(pieces[0])
      for (let i = 0; i < pieces.length; i++) {
        const url = await upcoming
        if (mine !== requestId.current) return                // stopped or replaced while downloading
        if (i + 1 < pieces.length) upcoming = fetchPiece(pieces[i + 1])   // prefetch the next piece while this one plays
        upcoming.catch(() => {})                               // a late failure is reported when its turn comes
        const audio = new Audio(url)
        audioRef.current = audio
        const finished = new Promise<void>((resolve, reject) => { audio.onended = () => resolve(); audio.onerror = () => reject(new Error('audio')) })
        finished.catch(() => {})                               // if play() itself fails first, this promise must not become an unhandled rejection
        await audio.play()
        if (mine === requestId.current) setState('playing')
        await finished
        if (mine !== requestId.current) return
      }
      if (mine === requestId.current) stop()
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
      // The icon stays small; the tap area is 44x44 (negative margins keep the layout tight).
      className="-mt-1 -ml-3 flex h-11 w-11 items-center justify-center rounded-lg text-jarvis-muted hover:text-jarvis-accent transition-colors"
    >
      {state === 'loading' ? <Loader2 size={14} className="animate-spin" /> : state === 'playing' ? <Square size={14} /> : <Volume2 size={14} />}
    </button>
  )
}
