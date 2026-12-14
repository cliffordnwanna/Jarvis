'use client'

import Link from 'next/link'
import { useMemo, useState } from 'react'
import { PanelLeftClose, Search, Settings, SquarePen, X } from 'lucide-react'
import { filterConversations, groupConversations, shortWhen, UNTITLED, type ConversationSummary } from '@/lib/conversation-list'

interface Props {
  conversations: ConversationSummary[]
  activeId: string | null
  timeZone: string
  now: number
  userName: string
  desktop: boolean                 // md and up: a column beside the chat; below: a drawer over it
  onSelect: (id: string) => void
  onNew: () => void
  onClose: () => void
}

const ROW = 'flex min-h-14 w-full items-center gap-3 rounded-lg px-3 text-left transition-colors'

// The conversation list, ChatGPT/Claude style: New chat and search on top, conversations grouped by day, Settings and the owner at the
// bottom. On a phone it is a drawer (closed by the scrim, the close button or Escape); on desktop a 288px column that can be collapsed.
export function Sidebar(p: Props) {
  const [query, setQuery] = useState('')
  const groups = useMemo(() => groupConversations(filterConversations(p.conversations, query), p.now, p.timeZone),
    [p.conversations, query, p.now, p.timeZone])

  return (
    <nav aria-label="Conversations" className="flex h-full w-72 flex-col border-r border-jarvis-border bg-jarvis-surface pt-[env(safe-area-inset-top)] pl-[env(safe-area-inset-left)]">
      <div className="flex shrink-0 items-center gap-1 px-2 py-2">
        <button onClick={p.onNew} className={`${ROW} min-h-11 flex-1 text-sm font-semibold text-jarvis-text hover:bg-jarvis-raised`}>
          <SquarePen size={18} aria-hidden="true" /> New chat
        </button>
        <button onClick={p.onClose} aria-label={p.desktop ? 'Hide conversations' : 'Close conversations'} title={p.desktop ? 'Hide conversations' : 'Close'}
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-jarvis-muted transition-colors hover:bg-jarvis-raised hover:text-jarvis-text">
          {p.desktop ? <PanelLeftClose size={18} /> : <X size={18} />}
        </button>
      </div>

      <label className="mx-2 mb-2 flex h-11 shrink-0 items-center gap-2 rounded-lg border border-jarvis-border bg-jarvis-bg px-3 text-jarvis-muted focus-within:border-jarvis-accent">
        <Search size={16} aria-hidden="true" />
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search chats" aria-label="Search chats"
          className="h-11 min-w-0 flex-1 bg-transparent text-sm text-jarvis-text placeholder:text-jarvis-muted focus:outline-none" />
      </label>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {groups.length === 0 && (
          <p className="px-3 py-4 text-sm text-jarvis-muted">{query.trim() ? 'No chats match.' : 'No conversations yet.'}</p>
        )}
        {groups.map(g => (
          <section key={g.label} aria-label={g.label} className="mt-2">
            <h2 className="px-3 pb-1 pt-2 text-xs font-semibold text-jarvis-muted">{g.label}</h2>
            <ul>
              {g.items.map(c => {
                const active = c.id === p.activeId
                return (
                  <li key={c.id}>
                    <button onClick={() => p.onSelect(c.id)} aria-current={active ? 'page' : undefined}
                      className={`${ROW} ${active ? 'bg-jarvis-raised text-jarvis-text' : 'text-jarvis-text hover:bg-jarvis-raised/60'}`}>
                      <span className="min-w-0 flex-1 truncate text-sm">{c.title || UNTITLED}</span>
                      <span className="shrink-0 text-xs text-jarvis-muted">{shortWhen(c.last_message_at, p.now, p.timeZone)}</span>
                    </button>
                  </li>
                )
              })}
            </ul>
          </section>
        ))}
      </div>

      <div className="shrink-0 border-t border-jarvis-border p-2 pb-[max(8px,env(safe-area-inset-bottom))]">
        <Link href="/settings" className={`${ROW} text-sm text-jarvis-text hover:bg-jarvis-raised`}>
          <span aria-hidden="true" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-jarvis-accent text-sm font-semibold text-white">
            {(p.userName || '?').trim().charAt(0).toUpperCase()}
          </span>
          <span className="min-w-0 flex-1 truncate">{p.userName || 'You'}</span>
          <Settings size={18} className="text-jarvis-muted" aria-hidden="true" />
          <span className="sr-only">Settings</span>
        </Link>
      </div>
    </nav>
  )
}
