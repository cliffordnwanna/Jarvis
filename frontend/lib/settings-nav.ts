// Settings navigation (UI pass D1): /settings, /settings/<section>, /settings/connections/<service>. Pure; unit-tested with node.

export const SECTIONS = [
  { id: 'profile', label: 'Profile' },
  { id: 'connections', label: 'Connections' },
  { id: 'notifications', label: 'Notifications' },
  { id: 'voice', label: 'Voice & dictation' },
  { id: 'about', label: 'About' },
] as const

export type SectionId = (typeof SECTIONS)[number]['id']
export const SERVICES = ['google_gmail', 'google_calendar', 'google_drive', 'portfolio', 'notion'] as const
export type ServiceId = (typeof SERVICES)[number]
export interface SettingsPlace { section: SectionId | null; service: ServiceId | null }

const isSection = (s: string): s is SectionId => SECTIONS.some(x => x.id === s)
const isService = (s: string): s is ServiceId => (SERVICES as readonly string[]).includes(s)

/** Anything unknown or too deep resolves to the list, so a stale or mistyped link never shows a blank screen. */
export function resolveSettings(path: string[]): SettingsPlace {
  const [section, service, ...rest] = path
  const none = { section: null, service: null }
  if (!section) return none
  if (!isSection(section) || rest.length) return none
  if (service === undefined) return { section, service: null }
  return section === 'connections' && isService(service) ? { section, service } : none
}

export function sectionLabel(id: SectionId): string {
  return SECTIONS.find(s => s.id === id)!.label
}

/** Where the phone's back button goes: one level up. */
export function backTarget(place: SettingsPlace): { href: string; label: string } | null {
  if (place.service) return { href: '/settings/connections', label: 'Connections' }
  if (place.section) return { href: '/settings', label: 'Settings' }
  return null
}
