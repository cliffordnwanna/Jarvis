'use client'

import { useEffect, useState } from 'react'
import { Sun, Users, Gift, Target, ChevronDown } from 'lucide-react'

interface BriefingData {
  briefing: string
  birthdays_soon: Array<{ name: string; days_until: number; person_id: string }>
  overdue_contacts: Array<{ name: string; strength: string; person_id: string }>
  events_today: Array<{ title: string; event_type: string }>
  stale_goals: string[]
  generated_at: string
}

interface MorningBriefCardProps {
  token: string
  onPersonClick?: (personId: string) => void
}

const ROW = 'flex min-h-11 w-full items-center justify-between rounded-lg px-2 text-left transition-colors hover:bg-jarvis-raised'

// The morning briefing at the top of Today, mornings only (05:00-12:00 on this device). Every control is 44px (UI pass D5).
export function MorningBriefCard({ token, onPersonClick }: MorningBriefCardProps) {
  const [data, setData] = useState<BriefingData | null>(null)
  const [loading, setLoading] = useState(true)
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    const hour = new Date().getHours()
    if (hour < 5 || hour >= 12) { setLoading(false); return }
    fetch(`${process.env.NEXT_PUBLIC_JARVIS_URL}/briefing/morning`, { headers: { Authorization: `Bearer ${token}` } })
      .then(r => r.json())
      .then(d => { setData(d); setLoading(false) })
      .catch(() => setLoading(false))
  }, [token])

  const hour = new Date().getHours()
  if (loading || !data?.briefing || hour < 5 || hour >= 12) return null

  return (
    <section aria-label="Morning briefing" className="mb-2 rounded-xl border border-jarvis-warning/20 bg-jarvis-warning/5 p-4">
      <div className="mb-2 flex items-center gap-2">
        <Sun size={16} className="text-jarvis-warning" aria-hidden="true" />
        <h3 className="text-sm font-semibold text-jarvis-warning">Morning briefing</h3>
        <span className="ml-auto text-xs text-jarvis-muted">
          {new Date().toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'short' })}
        </span>
      </div>

      <p className="mb-2 text-sm leading-relaxed text-jarvis-text">{data.briefing}</p>

      {!expanded ? (
        <button onClick={() => setExpanded(true)} aria-expanded="false"
          className="-ml-2 flex min-h-11 items-center gap-2 rounded-lg px-2 text-sm text-jarvis-muted transition-colors hover:bg-jarvis-raised hover:text-jarvis-text">
          <ChevronDown size={16} aria-hidden="true" />See details
        </button>
      ) : (
        <div className="mt-2 space-y-3 border-t border-jarvis-border pt-3">
          {data.birthdays_soon.length > 0 && (
            <div>
              <h4 className="mb-1 flex items-center gap-2 text-xs font-semibold text-jarvis-link"><Gift size={14} aria-hidden="true" />Birthdays soon</h4>
              {data.birthdays_soon.map(b => (
                <button key={b.person_id} onClick={() => onPersonClick?.(b.person_id)} className={ROW}>
                  <span className="text-sm text-jarvis-text">{b.name}</span>
                  <span className="text-xs text-jarvis-muted">{b.days_until === 0 ? 'Today' : b.days_until === 1 ? 'Tomorrow' : `In ${b.days_until} days`}</span>
                </button>
              ))}
            </div>
          )}

          {data.overdue_contacts.length > 0 && (
            <div>
              <h4 className="mb-1 flex items-center gap-2 text-xs font-semibold text-jarvis-warning"><Users size={14} aria-hidden="true" />Reach out to</h4>
              {data.overdue_contacts.slice(0, 3).map(p => (
                <button key={p.person_id} onClick={() => onPersonClick?.(p.person_id)} className={ROW}>
                  <span className="text-sm text-jarvis-text">{p.name}</span>
                  <span className={`text-xs ${p.strength === 'cold' ? 'text-jarvis-danger' : 'text-jarvis-warning'}`}>{p.strength}</span>
                </button>
              ))}
            </div>
          )}

          {data.stale_goals.length > 0 && (
            <div>
              <h4 className="mb-1 flex items-center gap-2 text-xs font-semibold text-jarvis-link"><Target size={14} aria-hidden="true" />Goals needing attention</h4>
              <ul className="list-disc space-y-1 pl-8 text-sm text-jarvis-muted">
                {data.stale_goals.map((g, i) => <li key={i}>{g}</li>)}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  )
}

export default MorningBriefCard
