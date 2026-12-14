'use client'

import Link from 'next/link'
import { Bell, MessageSquare, Plus, Settings } from 'lucide-react'
import { badgeLabel } from '@/lib/home-ui'

interface Props {
  onToggleSidebar: () => void
  onNewChat: () => void
  onToggleNudges: () => void
  nudgeCount: number
}

const ICON_BUTTON = 'relative flex h-11 min-w-[44px] items-center justify-center rounded-lg text-jarvis-muted transition-colors hover:bg-jarvis-accent/20 hover:text-jarvis-text'

// history (left) · title (centre) · New and notifications (right). The top padding keeps the title clear of the iOS status bar when the
// installed app runs with a translucent status bar (the page draws behind it); it is 0 in a normal browser tab.
export function AppHeader({ onToggleSidebar, onNewChat, onToggleNudges, nudgeCount }: Props) {
  const badge = badgeLabel(nudgeCount)
  return (
    <header className="shrink-0 border-b border-jarvis-border bg-jarvis-surface pt-[env(safe-area-inset-top)] pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)]">
      <div className="grid grid-cols-[auto_1fr_auto] items-center px-1">
        <div className="flex items-center">
          <button onClick={onToggleSidebar} className={ICON_BUTTON} aria-label="Conversations" title="Conversations">
            <MessageSquare size={20} />
          </button>
          <Link href="/settings" className={ICON_BUTTON} aria-label="Settings" title="Settings">
            <Settings size={20} />
          </Link>
        </div>
        <h1 className="text-center text-base font-semibold tracking-tight">JARVIS</h1>
        <div className="flex items-center">
          <button onClick={onNewChat} className={ICON_BUTTON} aria-label="New chat" title="New chat">
            <Plus size={20} />
          </button>
          <button
            onClick={onToggleNudges}
            className={ICON_BUTTON}
            aria-label={nudgeCount > 0 ? `Nudges (${nudgeCount})` : 'Nudges'}
            title="Nudges"
          >
            <Bell size={20} />
            {badge && (
              <span aria-hidden="true" className="absolute right-1 top-2 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-jarvis-danger-strong px-1 text-xs font-semibold leading-none text-white">
                {badge}
              </span>
            )}
          </button>
        </div>
      </div>
    </header>
  )
}
