// Cards in chat (UI pass E): the contract with backend/genui.py, checked with zod. Anything unknown, malformed, of another version or
// over the size limits is dropped (the text answer still shows). All card text is plain text: rendered by React, never as HTML/markdown.
import { z } from 'zod'

const text = (max: number) => z.string().max(max)
const CalendarEvent = z.object({ title: text(120), start: text(40).nullable(), end: text(40).nullable(), all_day: z.boolean(), location: text(120).nullable() })
const CalendarDay = z.object({ type: z.literal('calendar_day'), version: z.literal(1), props: z.object({ range: text(20), day: text(10), events: z.array(CalendarEvent).max(25) }) })
const EmailList = z.object({ type: z.literal('email_list'), version: z.literal(1), props: z.object({
  messages: z.array(z.object({ from: text(120), subject: text(120), date: text(60), ms: z.number().int().nullable() })).min(1).max(5) }) })
const Weather = z.object({ type: z.literal('weather'), version: z.literal(1), props: z.object({
  place: text(60), temp_c: z.number().finite(), condition: text(40), rain_chance: z.number().min(0).max(1).nullable(), raining_now: z.boolean() }) })

const CardSchema = z.discriminatedUnion('type', [CalendarDay, EmailList, Weather])
export type Card = z.infer<typeof CardSchema>
export type CalendarEventT = z.infer<typeof CalendarEvent>

export function parseCard(raw: unknown): Card | null {
  const r = CardSchema.safeParse(raw)
  return r.success ? r.data : null
}

/** "10:00 – 11:00" from the owner-local timestamps the server sends (no time-zone maths in the browser); "All day" for dates. */
export function eventTime(e: CalendarEventT): string {
  if (e.all_day) return 'All day'
  const hm = (iso: string | null) => (iso && /T\d{2}:\d{2}/.test(iso) ? iso.slice(11, 16) : '')
  const a = hm(e.start), b = hm(e.end)
  return a && b ? `${a} – ${b}` : a || b || ''
}

/** 'Bank of X <alerts@bank.example>' -> 'Bank of X' */
export function senderName(from: string): string {
  const m = from.match(/^\s*"?([^"<]+?)"?\s*<[^>]+>\s*$/)
  return m ? m[1].trim() : from.trim()
}
