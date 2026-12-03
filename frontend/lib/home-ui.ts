// Small pure helpers for the home screen (header, status row, composer). Unit-tested with node; no React in here.

export type WeatherKind = 'storm' | 'rain' | 'snow' | 'fog' | 'partly-day' | 'partly-night' | 'cloud' | 'night' | 'sun'

/** Which weather icon to show. Same rules the screen used before (it returned emoji), now returning a name. */
export function weatherKind(condition: string | undefined, isDay: boolean | undefined, precipMm: number | undefined): WeatherKind {
  const cond = (condition || '').toLowerCase()
  const day = isDay ?? true
  if (cond.includes('thunder')) return 'storm'
  if (cond.includes('rain') || cond.includes('drizzle') || cond.includes('shower')) return 'rain'      // the condition, not precipitation alone (that lingers after rain stops)
  if (cond.includes('snow')) return 'snow'
  if (cond.includes('fog') || cond.includes('mist')) return 'fog'
  if (cond.includes('partly')) return day ? 'partly-day' : 'partly-night'
  if (cond.includes('cloud') || cond.includes('overcast')) return 'cloud'
  if (!day) return 'night'
  return 'sun'
}

/** The bell badge: a count capped at 9+, nothing when there are no nudges. */
export function badgeLabel(count: number): string {
  if (!count || count < 1) return ''
  return count > 9 ? '9+' : String(count)
}

/** One short place name for the status row: the district when there is one, else the city. The full name goes in the detail sheet. */
/** A fix less accurate than this (metres) is approximate: the status row shows only the city, marked with "≈", never a neighbourhood. */
export const APPROX_FIX_M = 500

export function fixIsApproximate(meta: { fix_source?: string; fix_accuracy_m?: number | null } | undefined | null): boolean {
  return meta?.fix_source === 'default' || (typeof meta?.fix_accuracy_m === 'number' && meta.fix_accuracy_m > APPROX_FIX_M)
}

export function shortLocation(loc: { district?: string; city?: string } | undefined | null, approximate = false): string {
  if (approximate) { const city = (loc?.city || '').trim(); return city ? `≈ ${city}` : 'Locating…' }
  return (loc?.district || loc?.city || '').trim() || 'Locating…'
}

export function fullLocation(loc: { district?: string; city?: string } | undefined | null, approximate = false): string {
  if (approximate) { const city = (loc?.city || '').trim(); return city ? `${city} (approximate)` : 'Locating…' }
  const district = loc?.district?.trim(); const city = loc?.city?.trim()
  if (district && city && district !== city) return `${district}, ${city}`
  return city || district || 'Locating…'
}

export type ComposerAction = 'stop' | 'send' | 'live' | 'send-disabled'

/** What the one right-hand composer button does: Stop while a reply streams; Send once there is text; Live voice when the box is empty. */
export function composerAction(opts: { streaming: boolean; hasText: boolean; signedIn: boolean }): ComposerAction {
  if (opts.streaming) return 'stop'
  if (opts.hasText) return opts.signedIn ? 'send' : 'send-disabled'
  return opts.signedIn ? 'live' : 'send-disabled'
}

/** The size and offset the app should use. On iOS the on-screen keyboard shrinks the visual viewport, not the layout viewport,
 *  so a bottom-pinned composer ends up hidden behind the keyboard unless the app follows the visual viewport. */
export function viewportBox(vv: { height: number; offsetTop: number } | null | undefined, innerHeight: number): { height: number; top: number } | null {
  if (!vv || !(vv.height > 0)) return null
  // Only follow the visual viewport when it is actually smaller than the layout viewport (keyboard open); otherwise let CSS decide.
  if (vv.height >= innerHeight - 1 && vv.offsetTop === 0) return null
  return { height: Math.round(vv.height), top: Math.round(vv.offsetTop) }
}

// ---- weather wording -------------------------------------------------------------------------------------------------------------
export const WEATHER_FRESH_MS = 30 * 60_000
export const FIX_FRESH_MS = 15 * 60_000

export interface WeatherLike { raining_now?: boolean; forecast_1h_rain_prob?: number; fetched_at?: string }
export interface MetaLike { built_at?: string; fix_time_ms?: number; fix_source?: string; fix_accuracy_m?: number | null }

/** Can the weather be shown as CURRENT? Fresh data, for a real recent fix (not a default place, not an old GPS reading). */
export function weatherIsCurrent(weather: WeatherLike | undefined, meta: MetaLike | undefined, nowMs: number): boolean {
  if (!weather) return false
  const fetched = Date.parse(weather.fetched_at || meta?.built_at || '')
  if (!Number.isFinite(fetched) || nowMs - fetched > WEATHER_FRESH_MS) return false
  if (meta?.fix_source === 'default') return false
  const fix = meta?.fix_time_ms
  if (typeof fix !== 'number' || nowMs - fix > FIX_FRESH_MS) return false
  return true
}

/** "Raining now" only from the observed current condition on current data; a forecast is worded as a forecast; nothing otherwise. */
export function rainLabel(weather: WeatherLike | undefined, meta: MetaLike | undefined, nowMs: number): string {
  if (!weatherIsCurrent(weather, meta, nowMs)) return ''
  if (weather?.raining_now === true) return 'Raining now'
  const p = weather?.forecast_1h_rain_prob || 0
  return p > 0.4 ? `${Math.round(p * 100)}% chance of rain in the next hour` : ''
}

// ---- next timer or reminder ------------------------------------------------------------------------------------------------------
export function formatUntil(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m} min`
  const h = Math.floor(m / 60)
  if (h < 24) return m % 60 ? `${h}h ${m % 60}m` : `${h}h`
  const d = Math.floor(h / 24)
  return `${d} d`
}

export interface NextDue { kind: 'timer' | 'reminder'; title: string; until: string }

/** The soonest running timer or upcoming reminder, or null when there is none (the status row then shows nothing). */
export function nextDue(timer: { label: string; endsAt: number } | null, reminders: { title: string; scheduled_at: string }[], nowMs: number): NextDue | null {
  const items: { kind: 'timer' | 'reminder'; title: string; at: number }[] = []
  if (timer && timer.endsAt > nowMs) items.push({ kind: 'timer', title: timer.label, at: timer.endsAt })
  for (const r of Array.isArray(reminders) ? reminders : []) {
    const at = Date.parse(r.scheduled_at)
    if (Number.isFinite(at) && at > nowMs) items.push({ kind: 'reminder', title: r.title, at })
  }
  if (!items.length) return null
  items.sort((a, b) => a.at - b.at)
  const first = items[0]
  return { kind: first.kind, title: first.title, until: formatUntil(first.at - nowMs) }
}
