// Settings > Notifications > Telegram: parse what /telegram/link returns and format the 10-minute countdown.
// Pure, so it is unit-tested without a browser (tests/telegram-link.test.mjs).

export type LinkStatus = { linked: boolean; linkedAt: string | null; bot: string | null }
export type LinkCode = { code: string; expiresAt: number; bot: string | null; deepLink: string | null }

const CODE = /^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{8}$/
const BOT = /^[A-Za-z0-9_]{3,64}$/

function bot(value: unknown): string | null {
  return typeof value === 'string' && BOT.test(value) ? value : null
}

/** null = the server did not answer in the expected shape: treat the row as not offered. */
export function parseLinkStatus(body: any): LinkStatus | null {
  if (!body || typeof body !== 'object' || typeof body.linked !== 'boolean') return null
  return { linked: body.linked, linkedAt: body.linked && typeof body.linked_at === 'string' ? body.linked_at : null, bot: bot(body.bot_username) }
}

export function parseLinkCode(body: any): LinkCode | null {
  if (!body || typeof body.code !== 'string' || !CODE.test(body.code)) return null
  const expiresAt = Date.parse(body.expires_at)
  if (!Number.isFinite(expiresAt)) return null
  const name = bot(body.bot_username)
  const expected = name ? `https://t.me/${name}?start=${body.code}` : null
  return { code: body.code, expiresAt, bot: name, deepLink: expected && body.deep_link === expected ? expected : null }   // only ever a t.me link
}

export function secondsLeft(expiresAt: number, now: number = Date.now()): number {
  return Math.max(0, Math.ceil((expiresAt - now) / 1000))
}

export function countdown(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
