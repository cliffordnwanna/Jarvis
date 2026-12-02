'use client'

import { useEffect, useRef, useState } from 'react'
import { Check, Copy } from 'lucide-react'

// Copies a reply to the clipboard. Like the read-aloud button, the icon is small and the tap area is 44x44.
export function CopyButton({ text, onError }: { text: string; onError: (message: string) => void }) {
  const [copied, setCopied] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current) }, [])
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      timer.current = setTimeout(() => setCopied(false), 1500)
    } catch {
      onError('Could not copy. Select the text and copy it by hand.')
    }
  }
  return (
    <button
      type="button"
      onClick={() => void copy()}
      aria-label={copied ? 'Copied' : 'Copy this reply'}
      title={copied ? 'Copied' : 'Copy'}
      className="-mt-1 flex h-11 w-11 items-center justify-center rounded-lg text-jarvis-muted transition-colors hover:text-jarvis-accent"
    >
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </button>
  )
}
