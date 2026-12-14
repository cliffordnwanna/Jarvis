'use client'

import { useEffect, useState } from 'react'
import { Sun, Users, Gift, Target, ChevronRight } from 'lucide-react'

interface BriefingData {
  briefing: string
  birthdays_soon: Array<{ name: string; days_until: number; person_id: string }>
  overdue_contacts: Array<{ name: string; strength: string; person_id: string }>
  events_today: Array<{ title: string; event_type: string }>
  stale_goals: string[]
  generated_at: string
}

interface MorningBriefCardProps {
  token?: string
  onPersonClick?: (personId: string) => void
  // Legacy CopilotKit generative UI action props
  birthdays_json?: string
  overdue_json?: string
  follow_ups_json?: string
}

export function MorningBriefCard({ token, onPersonClick, birthdays_json, overdue_json }: MorningBriefCardProps) {
  const [data, setData] = useState<BriefingData | null>(null)
  const [loading, setLoading] = useState(!!token)
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    if (!token) return
    const hour = new Date().getHours()
    if (hour < 5 || hour >= 12) { setLoading(false); return }

    fetch(`${process.env.NEXT_PUBLIC_JARVIS_URL}/briefing/morning`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(r => r.json())
      .then(d => { setData(d); setLoading(false) })
      .catch(() => setLoading(false))
  }, [token])

  // CopilotKit generative UI fallback — render from props
  if (!token && (birthdays_json || overdue_json)) {
    const birthdays = birthdays_json ? JSON.parse(birthdays_json) : []
    const overdue = overdue_json ? JSON.parse(overdue_json) : []
    return (
      <div className="rounded-xl border border-jarvis-warning/20 bg-jarvis-warning/5 p-4">
        <div className="flex items-center gap-2 mb-2">
          <Sun size={14} className="text-jarvis-warning" />
          <span className="text-xs font-medium text-jarvis-warning">Morning Briefing</span>
        </div>
        {birthdays.length > 0 && (
          <p className="text-sm text-jarvis-text">Birthdays: {birthdays.map((b: any) => b.name).join(', ')}</p>
        )}
        {overdue.length > 0 && (
          <p className="text-sm text-jarvis-muted mt-1">Reach out: {overdue.map((p: any) => p.name).join(', ')}</p>
        )}
      </div>
    )
  }

  const hour = new Date().getHours()
  if (loading || !data || hour < 5 || hour >= 12) return null

  return (
    <div className="rounded-xl border border-jarvis-warning/20 bg-jarvis-warning/5 p-4 mb-4">
      <div className="flex items-center gap-2 mb-3">
        <Sun size={14} className="text-jarvis-warning" />
        <span className="text-xs font-medium text-jarvis-warning">Morning Briefing</span>
        <span className="text-xs text-jarvis-muted ml-auto">
          {new Date().toLocaleDateString('en-US', { weekday: 'long', month: 'short', day: 'numeric' })}
        </span>
      </div>

      <p className="text-sm text-jarvis-text leading-relaxed mb-3">{data.briefing}</p>

      {!expanded ? (
        <button
          onClick={() => setExpanded(true)}
          className="flex items-center gap-1 text-xs text-jarvis-muted hover:text-jarvis-text transition-colors"
        >
          <ChevronRight size={12} />
          See details
        </button>
      ) : (
        <div className="space-y-3 mt-3 pt-3 border-t border-jarvis-border">
          {data.birthdays_soon.length > 0 && (
            <div>
              <div className="flex items-center gap-2 mb-2">
                <Gift size={12} className="text-jarvis-link" />
                <span className="text-xs text-jarvis-link font-medium">Birthdays soon</span>
              </div>
              {data.birthdays_soon.map(b => (
                <button
                  key={b.person_id}
                  onClick={() => onPersonClick?.(b.person_id)}
                  className="flex items-center justify-between w-full text-left px-2 py-1 rounded-lg hover:bg-jarvis-raised transition-colors"
                >
                  <span className="text-sm text-jarvis-text">{b.name}</span>
                  <span className="text-xs text-jarvis-muted">
                    {b.days_until === 0 ? 'Today' : b.days_until === 1 ? 'Tomorrow' : `In ${b.days_until} days`}
                  </span>
                </button>
              ))}
            </div>
          )}

          {data.overdue_contacts.length > 0 && (
            <div>
              <div className="flex items-center gap-2 mb-2">
                <Users size={12} className="text-jarvis-warning" />
                <span className="text-xs text-jarvis-warning font-medium">Reach out to</span>
              </div>
              {data.overdue_contacts.slice(0, 3).map(p => (
                <button
                  key={p.person_id}
                  onClick={() => onPersonClick?.(p.person_id)}
                  className="flex items-center justify-between w-full text-left px-2 py-1 rounded-lg hover:bg-jarvis-raised transition-colors"
                >
                  <span className="text-sm text-jarvis-text">{p.name}</span>
                  <span className={`text-xs ${p.strength === 'cold' ? 'text-jarvis-danger' : 'text-jarvis-warning'}`}>
                    {p.strength}
                  </span>
                </button>
              ))}
            </div>
          )}

          {data.stale_goals.length > 0 && (
            <div>
              <div className="flex items-center gap-2 mb-2">
                <Target size={12} className="text-jarvis-link" />
                <span className="text-xs text-jarvis-link font-medium">Goals needing attention</span>
              </div>
              {data.stale_goals.map((g, i) => (
                <p key={i} className="text-sm text-jarvis-muted px-2">· {g}</p>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export default MorningBriefCard
