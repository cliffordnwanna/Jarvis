// The Today badge counts nudges the owner has not SEEN. Seen = the server says so (seen_at, or delivered on Telegram) or this device has
// shown them in Today. The per-device list makes opening Today clear the badge even before migration 013 adds seen_at. Pure; unit-tested.

export const SEEN_CAP = 300
type Store = { getItem(k: string): string | null; setItem(k: string, v: string): void } | null | undefined

const key = (userId: string) => `jarvis_seen_nudges:${userId}`

export function loadSeen(storage: Store, userId: string | null): Set<string> {
  if (!storage || !userId) return new Set()
  try {
    const raw = JSON.parse(storage.getItem(key(userId)) || '[]')
    return new Set(Array.isArray(raw) ? raw.filter((x: unknown) => typeof x === 'string') : [])
  } catch {
    return new Set()
  }
}

/** Adds ids (newest last) and keeps the newest SEEN_CAP. Returns the new set. Never throws (storage full or blocked: memory only). */
export function rememberSeen(storage: Store, userId: string | null, ids: string[]): Set<string> {
  const list = [...loadSeen(storage, userId)].filter(id => !ids.includes(id)).concat(ids).slice(-SEEN_CAP)
  if (storage && userId) {
    try { storage.setItem(key(userId), JSON.stringify(list)) } catch { /* memory only */ }
  }
  return new Set(list)
}

export function unseenCount(nudges: { id: string; seen?: boolean }[] | undefined, local: Set<string>): number {
  return (Array.isArray(nudges) ? nudges : []).filter(n => !n.seen && !local.has(n.id)).length
}
