// The sidebar's conversation list: date groups and short times in the owner's time zone, and title search. Pure; unit-tested with node.

export interface ConversationSummary {
  id: string
  title: string | null
  created_at: string
  last_message_at: string
}

export interface ConversationGroup { label: 'Today' | 'Yesterday' | 'Previous 7 days' | 'Earlier'; items: ConversationSummary[] }

const DAY = 86_400_000

/** Days between the owner's local calendar date of `ms` and of `now` (0 = same day, 1 = yesterday). NaN for a bad date. */
function daysAgo(ms: number, now: number, timeZone: string): number {
  if (!Number.isFinite(ms)) return NaN
  const day = (t: number) => {
    const [y, m, d] = new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(t).split('-').map(Number)
    return Date.UTC(y, m - 1, d)
  }
  return Math.round((day(now) - day(ms)) / DAY)
}

export function groupConversations(list: ConversationSummary[], now: number, timeZone: string): ConversationGroup[] {
  const sorted = [...list].sort((a, b) => (Date.parse(b.last_message_at) || 0) - (Date.parse(a.last_message_at) || 0))
  const groups: ConversationGroup[] = [{ label: 'Today', items: [] }, { label: 'Yesterday', items: [] }, { label: 'Previous 7 days', items: [] }, { label: 'Earlier', items: [] }]
  for (const c of sorted) {
    const d = daysAgo(Date.parse(c.last_message_at), now, timeZone)
    groups[d <= 0 ? 0 : d === 1 ? 1 : d < 7 ? 2 : 3].items.push(c)
  }
  return groups.filter(g => g.items.length > 0)
}

/** "09:05" today, "Yesterday", a weekday within the week, "30 Nov" this year, "30 Nov 2025" before. */
export function shortWhen(iso: string, now: number, timeZone: string): string {
  const ms = Date.parse(iso)
  const d = daysAgo(ms, now, timeZone)
  if (!Number.isFinite(d)) return ''
  if (d <= 0) return new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', hour12: false }).format(ms)
  if (d === 1) return 'Yesterday'
  if (d < 7) return new Intl.DateTimeFormat('en-GB', { timeZone, weekday: 'short' }).format(ms)
  const sameYear = new Intl.DateTimeFormat('en-GB', { timeZone, year: 'numeric' }).format(ms) === new Intl.DateTimeFormat('en-GB', { timeZone, year: 'numeric' }).format(now)
  return new Intl.DateTimeFormat('en-GB', { timeZone, day: 'numeric', month: 'short', ...(sameYear ? {} : { year: 'numeric' }) }).format(ms)
}

export const UNTITLED = 'New conversation'

export function filterConversations(list: ConversationSummary[], query: string): ConversationSummary[] {
  const q = query.trim().toLowerCase()
  if (!q) return list
  return list.filter(c => (c.title || UNTITLED).toLowerCase().includes(q))
}
