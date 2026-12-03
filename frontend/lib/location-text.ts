// The one-line location text for Settings. Pure logic, unit-tested with node.
// A position that is only accurate to more than APPROX_M metres (a desktop browser's Wi-Fi or IP fix is often kilometres off) is shown as
// approximate and without the neighbourhood.

export const APPROX_M = 500

export interface LocationInput {
  area?: string
  city?: string
  country?: string
  source?: string              // gps | cached | default | unknown
  fixAgeMin: number | null
  accuracyM: number | null
}

export function isApproximate(accuracyM: number | null | undefined, source?: string): boolean {
  return source === 'default' || (typeof accuracyM === 'number' && accuracyM > APPROX_M)
}

export function accuracyText(accuracyM: number): string {
  return accuracyM >= 1000 ? `±${(accuracyM / 1000).toFixed(1)} km` : `±${Math.round(accuracyM)} m`
}

export function locationLine(i: LocationInput): string {
  const approx = isApproximate(i.accuracyM, i.source)
  const place = (approx ? [i.city, i.country] : [i.area, i.city, i.country]).filter(Boolean).join(', ')
  const parts = [place || 'No location yet']
  if (i.fixAgeMin !== null) parts.push(i.fixAgeMin < 2 ? 'updated just now' : `updated ${i.fixAgeMin} min ago`)
  if (typeof i.accuracyM === 'number') parts.push(accuracyText(i.accuracyM))
  if (i.source === 'default') parts.push('a default place, not your position')
  else if (approx) parts.push('approximate')
  if (i.fixAgeMin !== null && i.fixAgeMin > 15) parts.push('may be out of date')
  return parts.join(' · ')
}
