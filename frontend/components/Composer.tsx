'use client'

import { AudioLines, Send, Square, Telescope } from 'lucide-react'
import { DictationButton } from '@/components/DictationButton'
import { composerAction } from '@/lib/home-ui'

interface Props {
  input: string
  onInputChange: (value: string) => void
  onKeyDown: (e: React.KeyboardEvent) => void
  onSend: () => void
  onStop: () => void
  onOpenLive: () => void
  streaming: boolean
  signedIn: boolean
  showSignInHint: boolean
  dictation: boolean                      // the dictation feature flag
  dictationDisabled: boolean
  getToken: () => Promise<string | null>
  onDictated: (text: string) => void
  onError: (message: string) => void
  deepAvailable: boolean                  // the Deep feature flag
  deep: boolean                           // Deep mode is switched on for the next message
  onToggleDeep: () => void
}

const ACTION = 'flex h-11 min-w-[44px] shrink-0 items-center justify-center rounded-xl transition-colors'

// Message box with dictation inside it, and ONE action button on the right: Stop while a reply streams, Send once there is
// text, Live voice when the box is empty. (It used to be three buttons side by side: dictate, Live, Send.)
// The bottom padding is the iOS home-indicator inset (at least 8px) and nothing else stacks on top of it.
export function Composer(p: Props) {
  const action = composerAction({ streaming: p.streaming, hasText: p.input.trim().length > 0, signedIn: p.signedIn })
  return (
    <div className="shrink-0 border-t border-jarvis-border bg-jarvis-surface px-3 pt-2 pb-[max(8px,env(safe-area-inset-bottom))] pl-[max(12px,env(safe-area-inset-left))] pr-[max(12px,env(safe-area-inset-right))]">
      <div className="mx-auto flex w-full max-w-3xl items-end gap-2">
        {p.deepAvailable && p.signedIn && (
          <button
            onClick={p.onToggleDeep}
            aria-pressed={p.deep}
            aria-label={p.deep ? 'Deep research is on: answers are checked against pages I read' : 'Turn on deep research'}
            title={p.deep ? 'Deep research: on (about 20 seconds, checked against sources)' : 'Deep research: off'}
            className={`${ACTION} border ${p.deep ? 'border-jarvis-accent bg-jarvis-accent/20 text-jarvis-accent' : 'border-jarvis-border bg-jarvis-bg text-jarvis-muted hover:text-jarvis-text'}`}
          >
            <Telescope size={18} />
          </button>
        )}
        <div className="relative min-w-0 flex-1">
          <textarea
            value={p.input}
            onChange={e => p.onInputChange(e.target.value)}
            onKeyDown={p.onKeyDown}
            placeholder="Message JARVIS..."
            rows={1}
            aria-label="Message JARVIS"
            className={`block w-full min-h-[44px] resize-none rounded-xl border border-jarvis-border bg-jarvis-bg px-3 py-2.5 text-sm text-jarvis-text placeholder:text-jarvis-muted transition-colors focus:border-jarvis-accent focus:outline-none ${
              p.signedIn && p.dictation ? 'pr-12' : ''
            }`}
            style={{ maxHeight: '100px' }}
          />
          {p.signedIn && p.dictation && (
            <div className="absolute bottom-0 right-0">
              <DictationButton inline getToken={p.getToken} disabled={p.dictationDisabled} onError={p.onError} onText={p.onDictated} />
            </div>
          )}
        </div>
        {action === 'stop' && (
          <button onClick={p.onStop} aria-label="Stop generating" title="Stop generating" className={`${ACTION} bg-jarvis-accent text-white hover:bg-jarvis-accent/80`}>
            <Square size={16} />
          </button>
        )}
        {(action === 'send' || action === 'send-disabled') && (
          <button
            onClick={p.onSend}
            disabled={action === 'send-disabled'}
            aria-label="Send message"
            title="Send message"
            className={`${ACTION} bg-jarvis-accent text-white hover:bg-jarvis-accent/80 disabled:cursor-not-allowed disabled:opacity-40`}
          >
            <Send size={18} />
          </button>
        )}
        {action === 'live' && (
          <button
            onClick={p.onOpenLive}
            aria-label="Open live voice conversation"
            title="Live voice conversation"
            className={`${ACTION} bg-jarvis-border text-jarvis-muted hover:bg-jarvis-accent/20 hover:text-jarvis-accent`}
          >
            <AudioLines size={20} />
          </button>
        )}
      </div>
      {p.showSignInHint && (
        <p className="mt-1 text-center text-xs text-jarvis-muted">
          <a href="/login" className="text-jarvis-accent hover:underline">Sign in</a> to chat
        </p>
      )}
    </div>
  )
}
