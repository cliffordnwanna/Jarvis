'use client'
// Settings (the gear in the header): quiet groups. Name, Connections (Gmail, Calendar, Drive, LivePortfolio), Notifications (Telegram), Dictation, Location.
// A row is hidden only when the server says the feature is not offered (404 / not configured). Any other failure shows
// "couldn't check" with a Retry, so a broken call is never mistaken for a missing feature. Technical detail stays in the server logs.
import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { supabase } from '../../lib/supabase'
import { locationLine } from '../../lib/location-text'
import { countdown, parseLinkCode, parseLinkStatus, secondsLeft, type LinkCode, type LinkStatus } from '../../lib/telegram-link'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'
const DICTATION = ['1', 'true', 'on', 'yes'].includes((process.env.NEXT_PUBLIC_DICTATION || '').toLowerCase())
const DICTATION_KEY = 'jarvis_dictation_send'     // read by the chat page

type PortfolioStatus = {
  enabled: boolean
  connected: boolean
  needs_reconnect?: boolean
  last_version: number | null
  last_synced_at: string | null
  last_error: string | null
  chunks: number
  suggested_name?: string | null
}
type Conflict = { topic: string; memory: string; portfolio: string }
type Service = { provider: string; label: string; can: string; status: 'not_connected' | 'connected' | 'needs_reconnect'; account_email: string | null; last_error: string | null }
type Connections = { google: { configured: boolean }; services: Service[] }
type Place = { city?: string; area?: string; country?: string }
type Where = { place: Place; source: string; fixAgeMin: number | null; accuracyM: number | null }
type Load<T> = { state: 'loading' } | { state: 'hidden' } | { state: 'failed' } | { state: 'ok'; data: T }

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const { data: { session } } = await supabase.auth.getSession()
  return fetch(`${JARVIS_URL}${path}`, { ...init, headers: { ...(init.headers || {}), Authorization: `Bearer ${session?.access_token || ''}` } })
}

async function load<T>(path: string): Promise<Load<T>> {
  try {
    const res = await call(path)
    if (res.status === 404) return { state: 'hidden' }          // the server does not offer this feature
    if (!res.ok) return { state: 'failed' }
    return { state: 'ok', data: await res.json() }
  } catch {
    return { state: 'failed' }
  }
}

async function loadWhere(): Promise<Load<Where>> {
  try {
    const ctx = await call('/context/latest')
    if (!ctx.ok) return { state: 'failed' }
    const state = await ctx.json()
    const meta = state?._meta || {}
    const ms = typeof meta.fix_time_ms === 'number' && meta.fix_time_ms > 0 ? meta.fix_time_ms : null
    const acc = typeof meta.fix_accuracy_m === 'number' && meta.fix_accuracy_m >= 0 ? meta.fix_accuracy_m : null
    return { state: 'ok', data: { place: state?.location || {}, source: meta.fix_source || 'unknown',
      fixAgeMin: ms ? Math.max(0, Math.round((Date.now() - ms) / 60000)) : null, accuracyM: acc } }
  } catch {
    return { state: 'failed' }
  }
}

const rowButton = 'min-h-[44px] min-w-[44px] px-4 rounded-lg border border-jarvis-border-strong text-sm text-jarvis-text disabled:opacity-50'
const dot = { connected: 'bg-jarvis-success', needs_reconnect: 'bg-jarvis-warning', not_connected: 'bg-jarvis-border-strong' } as const
const dotLabel = { connected: 'Connected', needs_reconnect: 'Reconnect needed', not_connected: 'Not connected' } as const

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  const id = `group-${title.toLowerCase()}`
  return (
    <section aria-labelledby={id} className="mt-8">
      <h2 id={id} className="text-xs font-medium uppercase tracking-wide text-jarvis-muted">{title}</h2>
      <div className="mt-2 divide-y divide-jarvis-border rounded-xl border border-jarvis-border">{children}</div>
    </section>
  )
}

function Row({ children, label, dotKind, detail, action }: { children?: React.ReactNode; label: string; dotKind?: keyof typeof dot; detail?: string; action?: React.ReactNode }) {
  return (
    <div className="flex min-h-[56px] items-center gap-3 px-4 py-2">
      {dotKind && <span role="img" aria-label={dotLabel[dotKind]} className={`h-2.5 w-2.5 shrink-0 rounded-full ${dot[dotKind]}`} />}
      <div className="min-w-0 flex-1">
        <div className="text-jarvis-text">{label}</div>
        {detail && <div className="truncate text-xs text-jarvis-muted">{detail}</div>}
        {children}
      </div>
      {action}
    </div>
  )
}

function Failed({ what, retry }: { what: string; retry: () => void }) {
  return (
    <div className="flex min-h-[56px] items-center gap-3 px-4 py-2">
      <p role="alert" className="flex-1 text-sm text-jarvis-danger">{what}: couldn&apos;t check.</p>
      <button className={rowButton} onClick={retry}>Retry</button>
    </div>
  )
}

// Notifications > Telegram. Link asks the server for a one-time code (10 minutes) and shows it with the bot's name and an "Open Telegram"
// link that sends "/start <code>"; while the code shows, the status is re-read every 3 s so the row turns to Linked by itself.
function TelegramRow({ status, reload, say }: { status: LinkStatus; reload: () => Promise<LinkStatus | null>; say: (m: string) => void }) {
  const [code, setCode] = useState<LinkCode | null>(null)
  const [left, setLeft] = useState(0)
  const [expired, setExpired] = useState(false)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!code) return
    const tick = () => {
      const s = secondsLeft(code.expiresAt)
      setLeft(s)
      if (s === 0) { setCode(null); setExpired(true) }
    }
    tick()
    const t = window.setInterval(tick, 1000)
    const p = window.setInterval(async () => {
      const next = await reload()
      if (next?.linked) { setCode(null); say('Linked. JARVIS can message you on Telegram.') }
    }, 3000)
    return () => { window.clearInterval(t); window.clearInterval(p) }
  }, [code, reload, say])

  const link = async () => {
    setBusy(true); setExpired(false); say('')
    try {
      const res = await call('/telegram/link', { method: 'POST' })
      const body = await res.json().catch(() => ({}))
      const parsed = res.ok ? parseLinkCode(body) : null
      if (parsed) setCode(parsed)
      else say(!res.ok && typeof body.detail === 'string' ? body.detail : 'Could not create a code. Try again.')
    } catch { say('Could not reach JARVIS.') }
    setBusy(false)
  }
  const unlink = async () => {
    setBusy(true); say('')
    try {
      const res = await call('/telegram/link', { method: 'DELETE' })
      say(res.ok ? 'Unlinked. JARVIS will not message you on Telegram.' : 'Could not unlink. Try again.')
    } catch { say('Could not reach JARVIS.') }
    await reload()
    setBusy(false)
  }

  if (status.linked) {
    return <Row label="Telegram" dotKind="connected" detail={`Linked${status.linkedAt ? ` ${new Date(status.linkedAt).toLocaleDateString()}` : ''}`}
      action={<button className={rowButton} disabled={busy} aria-label="Unlink Telegram" onClick={unlink}>Unlink</button>} />
  }
  return (
    <Row label="Telegram" dotKind="not_connected" detail={code ? undefined : expired ? 'That code expired.' : 'Not linked'}
      action={!code && <button className={rowButton} disabled={busy} aria-label={expired ? 'Get a new code' : 'Link Telegram'} onClick={link}>{expired ? 'New code' : 'Link'}</button>}>
      {code && (
        <div className="mt-2 pb-1">
          <p className="text-sm">{code.deepLink ? 'Tap Open Telegram, or send the code to ' : 'Send the code to '}{code.bot ? <span className="text-jarvis-text">@{code.bot}</span> : 'the JARVIS bot'}.</p>
          <p data-testid="telegram-code" className="mt-1 select-all font-mono text-title tracking-[0.2em] text-jarvis-text">{code.code}</p>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            {code.deepLink && <a href={code.deepLink} target="_blank" rel="noopener noreferrer" className={`${rowButton} inline-flex items-center`}>Open Telegram</a>}
            <span data-testid="telegram-countdown" className="text-xs tabular-nums" aria-live="off">Expires in {countdown(left)}</span>
          </div>
        </div>
      )}
    </Row>
  )
}

export default function SettingsPage() {
  const [portfolio, setPortfolio] = useState<Load<PortfolioStatus>>({ state: 'loading' })
  const [connections, setConnections] = useState<Load<Connections>>({ state: 'loading' })
  const [where, setWhere] = useState<Load<Where>>({ state: 'loading' })
  const [telegram, setTelegram] = useState<Load<LinkStatus>>({ state: 'loading' })
  const [name, setName] = useState('')
  const [savedName, setSavedName] = useState<string | null>(null)       // null = not loaded yet
  const [profileFailed, setProfileFailed] = useState(false)
  const [sendDictated, setSendDictated] = useState(false)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [conflicts, setConflicts] = useState<Conflict[] | null>(null)

  const loadPortfolio = useCallback(async () => setPortfolio(await load<PortfolioStatus>('/portfolio/status')), [])
  const loadConnections = useCallback(async () => {
    const r = await load<Connections>('/connections')
    setConnections(r.state === 'ok' && (!r.data.google?.configured || !Array.isArray(r.data.services)) ? { state: 'hidden' } : r)     // credentials not set on the server: nothing to offer yet
  }, [])
  const loadWhereNow = useCallback(async () => setWhere(await loadWhere()), [])
  const loadTelegram = useCallback(async (): Promise<LinkStatus | null> => {
    const r = await load<unknown>('/telegram/link')
    const parsed = r.state === 'ok' ? parseLinkStatus(r.data) : null
    setTelegram(r.state === 'ok' ? (parsed ? { state: 'ok', data: parsed } : { state: 'hidden' }) : r)
    return parsed
  }, [])
  const say = useCallback((m: string) => setMessage(m), [])
  const loadProfile = useCallback(async () => {
    try {
      const res = await call('/users/profile')
      if (!res.ok) throw new Error()
      const p = await res.json()
      setSavedName(p?.display_name || '')
      setName(p?.display_name || '')
      setProfileFailed(false)
    } catch {
      setProfileFailed(true)
    }
  }, [])

  const saveName = async (value: string) => {                              // on blur: no Save button
    const next = value.trim()
    if (!next || next === savedName) { if (!next) setName(savedName || ''); return }
    try {
      const res = await call('/users/profile', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ display_name: next }) })
      if (!res.ok) throw new Error()
      setSavedName(next)
      setName(next)
      setMessage(`Saved. JARVIS will call you ${next}.`)
    } catch {
      setMessage('Could not save your name. Try again.')
    }
  }
  const toggleDictated = (on: boolean) => {
    setSendDictated(on)
    try { window.localStorage.setItem(DICTATION_KEY, on ? '1' : '0') } catch {}
  }

  useEffect(() => {
    loadWhereNow()
    loadProfile()
    try { setSendDictated(window.localStorage.getItem(DICTATION_KEY) === '1') } catch {}
    loadPortfolio()
    loadConnections()
    loadTelegram()
    const q = new URLSearchParams(window.location.search)
    const outcome = q.get('portfolio')
    if (outcome === 'connected') setMessage('Connected. The first sync is running; refresh in a moment.')
    if (outcome === 'declined') setMessage('You did not approve the connection, so nothing changed.')
    if (outcome === 'error') setMessage('The connection could not be completed. Try again.')
    const conn = q.get('connection')
    if (conn === 'connected') setMessage('Connected.')
    if (conn === 'declined') setMessage('You did not approve the connection, so nothing changed.')
    if (conn === 'error') setMessage(`The connection could not be completed${q.get('reason') ? `: ${q.get('reason')}` : '. Try again.'}`)
  }, [loadPortfolio, loadConnections, loadWhereNow, loadProfile, loadTelegram])

  const run = async (path: string, init?: RequestInit, done?: (body: any) => void, after: () => void = loadPortfolio) => {
    setBusy(true)
    setMessage('')
    try {
      const res = await call(path, init)
      const body = await res.json().catch(() => ({}))
      if (!res.ok) setMessage(typeof body.detail === 'string' ? body.detail : 'That did not work.')
      else done?.(body)
    } catch {
      setMessage('Could not reach JARVIS.')
    }
    setBusy(false)
    after()
  }

  const status = portfolio.state === 'ok' ? portfolio.data : null
  const showConnections = connections.state !== 'hidden' || portfolio.state !== 'hidden'
  const syncFailed = !!status?.last_error

  return (
    <div className="fixed inset-0 overflow-y-auto overscroll-contain bg-jarvis-bg" data-testid="settings-scroll">
    <div className="mx-auto max-w-xl px-6 pt-[max(24px,env(safe-area-inset-top))] pb-[max(64px,calc(env(safe-area-inset-bottom)+40px))] text-jarvis-muted">
      <Link href="/" className="inline-flex min-h-[44px] items-center text-jarvis-muted hover:text-jarvis-text">← Back to chat</Link>
      <h1 className="text-title font-semibold text-jarvis-text">Settings</h1>
      {message && <p role="status" className="mt-4 text-sm text-jarvis-text">{message}</p>}

      <Group title="Name">
        {profileFailed && <Failed what="Name" retry={loadProfile} />}
        {!profileFailed && savedName !== null && (
          <div className="px-4 py-2">
            <label htmlFor="display-name" className="sr-only">What JARVIS should call you</label>
            <input id="display-name" value={name} maxLength={60} placeholder="What JARVIS should call you" enterKeyHint="done"
              onChange={(e) => setName(e.target.value)} onBlur={(e) => void saveName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
              className="min-h-[44px] w-full rounded-lg bg-transparent text-base text-jarvis-text outline-none placeholder:text-jarvis-muted" />
            {status?.suggested_name && status.suggested_name !== name.trim() && (
              <button className="min-h-[44px] text-sm text-jarvis-link" onClick={() => { setName(status.suggested_name || ''); void saveName(status.suggested_name || '') }}>
                Use &ldquo;{status.suggested_name}&rdquo; from LivePortfolio
              </button>
            )}
          </div>
        )}
      </Group>

      {showConnections && (
        <Group title="Connections">
          <p className="px-4 pt-3 text-xs">Personal Google accounts only</p>
          {connections.state === 'failed' && <Failed what="Google connections" retry={loadConnections} />}
          {connections.state === 'ok' && connections.data.services.map((s) => (
            <Row key={s.provider} label={s.label} dotKind={s.status}
              detail={s.status === 'connected' ? (s.account_email || undefined) : s.status === 'needs_reconnect' ? 'Reconnect needed' : undefined}
              action={s.status === 'connected' ? (
                <button className={rowButton} disabled={busy} aria-label={`Disconnect ${s.label}`}
                  onClick={() => run(`/connections/${s.provider}`, { method: 'DELETE' }, undefined, loadConnections)}>Disconnect</button>
              ) : (
                <button className={rowButton} disabled={busy} aria-label={`${s.status === 'needs_reconnect' ? 'Reconnect' : 'Connect'} ${s.label}`}
                  onClick={() => run(`/connections/${s.provider}/connect`, { method: 'POST' }, (b) => { window.location.href = b.url }, loadConnections)}>
                  {s.status === 'needs_reconnect' ? 'Reconnect' : 'Connect'}
                </button>
              )} />
          ))}

          {portfolio.state === 'failed' && <Failed what="LivePortfolio" retry={loadPortfolio} />}
          {status && (
            <Row label="LivePortfolio" dotKind={status.connected ? 'connected' : status.needs_reconnect ? 'needs_reconnect' : 'not_connected'}
              detail={status.connected
                ? (syncFailed ? 'Sync failed, tap to retry' : `${status.last_version ? `Version ${status.last_version}` : 'Connected'}${status.last_synced_at ? ` · synced ${new Date(status.last_synced_at).toLocaleDateString()}` : ''}`)
                : status.needs_reconnect ? 'Reconnect needed' : undefined}
              action={
                <div className="flex gap-2">
                  {status.connected && (
                    <button className={rowButton} disabled={busy} aria-label="Sync LivePortfolio"
                      onClick={() => run('/portfolio/sync', { method: 'POST' }, (b) => setMessage(b.status === 'error' ? 'Sync failed, tap to retry' : `Sync ${b.status}.`))}>
                      {syncFailed ? 'Retry' : 'Sync'}
                    </button>
                  )}
                  {status.connected ? (
                    <button className={rowButton} disabled={busy} aria-label="Disconnect LivePortfolio"
                      onClick={() => run('/portfolio/connection', { method: 'DELETE' }, () => setConflicts(null))}>Disconnect</button>
                  ) : (
                    <button className={rowButton} disabled={busy} aria-label={status.needs_reconnect ? 'Reconnect LivePortfolio' : 'Connect LivePortfolio'}
                      onClick={() => run('/portfolio/connect', { method: 'POST' }, (b) => { window.location.href = b.url })}>{status.needs_reconnect ? 'Reconnect' : 'Connect'}</button>
                  )}
                </div>
              } />
          )}
        </Group>
      )}

      {(telegram.state === 'ok' || telegram.state === 'failed') && (
        <Group title="Notifications">
          {telegram.state === 'failed' && <Failed what="Telegram" retry={() => void loadTelegram()} />}
          {telegram.state === 'ok' && <TelegramRow status={telegram.data} reload={loadTelegram} say={say} />}
        </Group>
      )}

      {DICTATION && (
        <Group title="Dictation">
          <label className="flex min-h-[56px] cursor-pointer select-none items-center justify-between gap-3 px-4 py-2 text-jarvis-text">
            <span>Send dictated messages immediately</span>
            <input type="checkbox" role="switch" className="h-6 w-6 shrink-0" checked={sendDictated} onChange={(e) => toggleDictated(e.target.checked)} />
          </label>
        </Group>
      )}

      <Group title="Location">
        {where.state === 'failed' && <Failed what="Location" retry={loadWhereNow} />}
        {where.state === 'ok' && (
          <p className="min-h-[56px] px-4 py-4 text-jarvis-text">
            {locationLine({ ...where.data.place, source: where.data.source, fixAgeMin: where.data.fixAgeMin, accuracyM: where.data.accuracyM })}
          </p>
        )}
      </Group>

      {status?.connected && (
        <details className="mt-8 text-sm">
          <summary className="flex min-h-[44px] cursor-pointer items-center text-jarvis-muted">Advanced</summary>
          <button className={`${rowButton} mt-1`} disabled={busy} onClick={() => run('/portfolio/conflicts', undefined, (b) => setConflicts(b.conflicts || []))}>
            Check for differences
          </button>
          {conflicts && (
            <div className="mt-3" aria-live="polite">
              {conflicts.length === 0 ? <p>No differences found between your memory and your portfolio.</p> : (
                <>
                  <p className="text-jarvis-text">Memory and portfolio disagree on {conflicts.length} thing{conflicts.length === 1 ? '' : 's'}. Nothing was changed. Tell JARVIS in chat which one is current.</p>
                  <ul className="mt-2 space-y-3">
                    {conflicts.map((c, i) => (
                      <li key={i} className="rounded-lg border border-jarvis-border p-3">
                        <div className="text-jarvis-text">{c.topic}</div>
                        <div>Memory: {c.memory}</div>
                        <div>Portfolio: {c.portfolio}</div>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          )}
        </details>
      )}
    </div>
    </div>
  )
}
