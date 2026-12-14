'use client'
// Cards in chat (UI pass E, NEXT_PUBLIC_GENUI=1). Each card's props are already checked by lib/genui-schema.ts. Every string is third-party
// or tool data and is rendered as plain React text (never HTML, never markdown). Icons come from this fixed set only. The props are plain
// data, so they can later be used unchanged as CopilotKit useRenderTool renderers if that is ever adopted.
import { CalendarDays, Cloud, CloudRain, Mail, MapPin, Sun } from 'lucide-react'
import { eventTime, senderName, type Card } from '@/lib/genui-schema'
import { shortWhen } from '@/lib/conversation-list'

const CARD = 'w-full max-w-md overflow-hidden rounded-xl border border-jarvis-border bg-jarvis-raised'

function Header({ icon, title, aside }: { icon: React.ReactNode; title: string; aside?: string }) {
  return (
    <div className="flex items-center gap-2 border-b border-jarvis-border px-4 py-2">
      <span className="text-jarvis-link" aria-hidden="true">{icon}</span>
      <h3 className="text-sm font-semibold text-jarvis-text">{title}</h3>
      {aside && <span className="ml-auto text-xs text-jarvis-muted">{aside}</span>}
    </div>
  )
}

function CalendarDay({ props }: { props: Extract<Card, { type: 'calendar_day' }>['props'] }) {
  const title = props.range === 'tomorrow' ? 'Tomorrow' : props.range === 'week' ? 'This week' : props.range === 'today' ? 'Today' : props.day
  return (
    <section aria-label={`Calendar: ${title}`} className={CARD}>
      <Header icon={<CalendarDays size={16} />} title={title} aside={`${props.events.length} event${props.events.length === 1 ? '' : 's'}`} />
      {props.events.length === 0
        ? <p className="px-4 py-3 text-sm text-jarvis-muted">Nothing on the calendar.</p>
        : (
          <ul className="divide-y divide-jarvis-border">
            {props.events.map((e, i) => (
              <li key={i} className="flex gap-3 px-4 py-2">
                <span className="w-24 shrink-0 pt-px text-xs tabular-nums text-jarvis-muted">{eventTime(e)}</span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm text-jarvis-text">{e.title}</span>
                  {e.location && <span className="flex items-center gap-1 text-xs text-jarvis-muted"><MapPin size={12} aria-hidden="true" />{e.location}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
    </section>
  )
}

function EmailList({ props, timeZone }: { props: Extract<Card, { type: 'email_list' }>['props']; timeZone: string }) {
  return (
    <section aria-label="Email" className={CARD}>
      <Header icon={<Mail size={16} />} title="Email" aside={`${props.messages.length}`} />
      <ul className="divide-y divide-jarvis-border">
        {props.messages.map((m, i) => (
          <li key={i} className="px-4 py-2">
            <div className="flex items-baseline gap-2">
              <span className="min-w-0 flex-1 truncate text-sm font-semibold text-jarvis-text">{senderName(m.from)}</span>
              <span className="shrink-0 text-xs text-jarvis-muted">{m.ms ? shortWhen(new Date(m.ms).toISOString(), Date.now(), timeZone) : ''}</span>
            </div>
            <div className="truncate text-sm text-jarvis-muted">{m.subject}</div>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Weather({ props }: { props: Extract<Card, { type: 'weather' }>['props'] }) {
  const wet = props.raining_now || (props.rain_chance ?? 0) >= 0.5
  const Icon = wet ? CloudRain : /cloud|overcast/i.test(props.condition) ? Cloud : Sun
  return (
    <section aria-label="Weather" className={`${CARD} flex items-center gap-4 px-4 py-3`}>
      <Icon size={32} strokeWidth={1.5} className="shrink-0 text-jarvis-link" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <div className="text-title tabular-nums text-jarvis-text">{Math.round(props.temp_c)}°C</div>
        <div className="truncate text-sm text-jarvis-muted">{[props.condition, props.place].filter(Boolean).join(' · ')}</div>
      </div>
      {props.raining_now
        ? <span className="text-sm text-jarvis-link">Raining now</span>
        : props.rain_chance !== null && <span className="text-sm text-jarvis-muted">{Math.round(props.rain_chance * 100)}% rain</span>}
    </section>
  )
}

export function GenuiCard({ card, timeZone }: { card: Card; timeZone: string }) {
  switch (card.type) {
    case 'calendar_day': return <CalendarDay props={card.props} />
    case 'email_list': return <EmailList props={card.props} timeZone={timeZone} />
    case 'weather': return <Weather props={card.props} />
  }
}
