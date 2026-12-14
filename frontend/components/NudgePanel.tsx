'use client'

import { useEffect, useState, useCallback } from 'react'
import { X, CloudRain, Calendar, Target, Users, Gift, Bell } from 'lucide-react'
import { MorningBriefCard } from './MorningBriefCard'
import type { Nudge } from '@/types'

interface NudgePanelProps {
  token: string
  onPersonClick?: (personId: string) => void
  onGoalTouch?: (message: string) => void
  onClose?: () => void
  // Legacy props from original page.tsx wiring
  nudges?: Nudge[]
  onDismiss?: (id: string) => void
}

const NUDGE_ICONS: Record<string, React.ReactNode> = {
  weather: <CloudRain size={14} className="text-jarvis-link" />,
  morning_briefing: <CloudRain size={14} className="text-jarvis-success" />,
  calendar: <Calendar size={14} className="text-jarvis-link" />,
  goal: <Target size={14} className="text-jarvis-link" />,
  relationship_birthday: <Gift size={14} className="text-jarvis-link" />,
  relationship_cooling: <Users size={14} className="text-jarvis-warning" />,
  relationship_followup: <Users size={14} className="text-jarvis-success" />,
}

const PRIORITY_ORDER = ['high', 'medium', 'low']

const PRIORITY_BORDER: Record<string, string> = {
  high: 'border-jarvis-danger/30',
  medium: 'border-jarvis-warning/20',
  low: 'border-jarvis-border',
}

const NUDGE_TYPE_STYLE: Record<string, { border: string; bg: string; dot: string }> = {
  morning_briefing: {
    border: 'border-jarvis-success/30',
    bg: 'bg-jarvis-success/5',
    dot: 'bg-jarvis-success',
  },
}

export function NudgePanel({ token, onPersonClick, onGoalTouch, onClose }: NudgePanelProps) {
  const [nudges, setNudges] = useState<Nudge[]>([])
  const [dismissing, setDismissing] = useState<Set<string>>(new Set())

  const fetchNudges = useCallback(async () => {
    try {
      const res = await fetch(`${process.env.NEXT_PUBLIC_JARVIS_URL}/nudges`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!res.ok) return
      const data: Nudge[] = await res.json()
      const sorted = data.sort((a, b) => {
        const pa = PRIORITY_ORDER.indexOf(a.priority)
        const pb = PRIORITY_ORDER.indexOf(b.priority)
        if (pa !== pb) return pa - pb
        return new Date(b.delivered_at).getTime() - new Date(a.delivered_at).getTime()
      })
      setNudges(sorted.slice(0, 8))
    } catch {}
  }, [token])

  useEffect(() => {
    fetchNudges()
    const interval = setInterval(fetchNudges, 60_000)
    return () => clearInterval(interval)
  }, [fetchNudges])

  const dismiss = useCallback(async (id: string) => {
    setDismissing(prev => new Set(prev).add(id))
    try {
      await fetch(`${process.env.NEXT_PUBLIC_JARVIS_URL}/nudges/${id}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` },
      })
      setNudges(prev => prev.filter(n => n.id !== id))
    } catch {}
    setDismissing(prev => { const s = new Set(prev); s.delete(id); return s })
  }, [token])

  return (
    <aside aria-label="Today" className="flex h-full w-full flex-col bg-jarvis-surface">
      <div className="flex shrink-0 items-center justify-between border-b border-jarvis-border py-1 pl-4 pr-1">
        <h2 className="text-sm font-semibold text-jarvis-text">Today</h2>
        {onClose && (
          <button onClick={onClose} aria-label="Close Today" title="Close"
            className="flex h-11 w-11 items-center justify-center rounded-lg text-jarvis-muted transition-colors hover:bg-jarvis-raised hover:text-jarvis-text">
            <X size={18} />
          </button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-3 flex flex-col gap-2">
        <MorningBriefCard token={token} onPersonClick={onPersonClick} />

        {nudges.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-12 text-center">
            <Bell size={22} className="text-jarvis-muted mb-3" />
            <p className="text-sm text-jarvis-muted">No nudges right now.</p>
            <p className="text-xs text-jarvis-muted mt-1">JARVIS will notify you when something needs attention.</p>
          </div>
        ) : (
          nudges.map(nudge => {
            const typeStyle = NUDGE_TYPE_STYLE[nudge.nudge_type]
            const borderClass = typeStyle ? typeStyle.border : (PRIORITY_BORDER[nudge.priority] || 'border-jarvis-border')
            const bgClass = typeStyle ? typeStyle.bg : (nudge.priority === 'high' ? 'bg-jarvis-danger/5' : 'bg-jarvis-raised')
            const dotColor = typeStyle ? typeStyle.dot : 'bg-jarvis-danger-strong'
            return (
            <article
              key={nudge.id}
              aria-label={nudge.message}
              className={`rounded-xl border transition-all duration-200 ${borderClass} ${bgClass} ${dismissing.has(nudge.id) ? 'scale-95 opacity-0' : 'scale-100 opacity-100'}`}
            >
              <div className="flex items-start gap-3 py-1 pl-3 pr-1">
                <div className="relative mt-3 shrink-0" aria-hidden="true">
                  {NUDGE_ICONS[nudge.nudge_type] || <Bell size={16} className="text-jarvis-muted" />}
                  {(nudge.priority === 'high' || typeStyle) && <span className={`absolute -right-1 -top-1 h-2 w-2 rounded-full ${dotColor}`} />}
                </div>
                <p className="min-w-0 flex-1 py-2 text-sm leading-snug text-jarvis-text">{nudge.message}</p>
                <button onClick={() => dismiss(nudge.id)} aria-label="Dismiss" title="Dismiss"
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-jarvis-muted transition-colors hover:bg-jarvis-raised hover:text-jarvis-text">
                  <X size={16} />
                </button>
              </div>

              {((nudge.nudge_type.startsWith('relationship') && nudge.person_id) || nudge.nudge_type === 'goal') && (
                <div className="flex gap-2 pb-1 pl-9 pr-3">
                  {nudge.nudge_type.startsWith('relationship') && nudge.person_id && (
                    <button onClick={() => onPersonClick?.(nudge.person_id!)}
                      className="inline-flex min-h-11 items-center rounded-lg px-2 text-sm text-jarvis-link hover:bg-jarvis-raised">
                      View profile
                    </button>
                  )}
                  {nudge.nudge_type === 'goal' && (
                    <button onClick={() => { onGoalTouch?.(nudge.message); dismiss(nudge.id) }}
                      className="inline-flex min-h-11 items-center rounded-lg px-2 text-sm text-jarvis-success hover:bg-jarvis-raised">
                      Mark done today
                    </button>
                  )}
                </div>
              )}
            </article>
          )})
        )}
      </div>
    </aside>
  )
}

export default NudgePanel
