// Small pure helpers for the home screen (header, status row, composer). Unit-tested with node; no React in here.

export type WeatherKind = 'storm' | 'rain' | 'snow' | 'fog' | 'partly-day' | 'partly-night' | 'cloud' | 'night' | 'sun'

/** Which weather icon to show. Same rules the screen used before (it returned emoji), now returning a name. */
export function weatherKind(condition: string | undefined, isDay: boolean | undefined, precipMm: number | undefined): WeatherKind {
  const cond = (condition || '').toLowerCase()
  const day = isDay ?? true
  if (cond.includes('thunder')) return 'storm'
  if ((precipMm || 0) > 0.1 || cond.includes('rain') || cond.includes('drizzle')) return 'rain'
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
export function shortLocation(loc: { district?: string; city?: string } | undefined | null): string {
  return (loc?.district || loc?.city || '').trim() || 'Locating…'
}

export function fullLocation(loc: { district?: string; city?: string } | undefined | null): string {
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
