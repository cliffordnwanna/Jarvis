'use client'
// Settings (the gear in the header). Only what exists now: Connections (Google: Gmail, Calendar, Drive), LivePortfolio, and your location and time zone.
// A section is hidden only when the server says the feature is not offered (404 / not configured). Any other failure shows
// "couldn't check status" with a Retry, so a broken call is never mistaken for a missing feature.
import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { supabase } from '../../lib/supabase'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'

type PortfolioStatus = {
  enabled: boolean
  connected: boolean
  last_version: number | null
  last_synced_at: string | null
  last_error: string | null
  chunks: number
}
type Conflict = { topic: string; memory: string; portfolio: string }
type Service = { provider: string; label: string; can: string; status: 'not_connected' | 'connected' | 'needs_reconnect'; account_email: string | null; last_error: string | null }
type Connections = { google: { configured: boolean }; services: Service[] }
type Place = { city?: string; area?: string; country?: string }
type Where = { place: Place; source: string; fixAgeMin: number | null; timezone: string | null }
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

const SOURCE_TEXT: Record<string, string> = { gps: 'browser GPS', cached: 'browser GPS, replayed from an earlier visit', default: "a default place, not your position" }

async function loadWhere(): Promise<Load<Where>> {
  try {
    const [ctx, profile] = await Promise.all([call('/context/latest'), call('/users/profile')])
    if (!ctx.ok) return { state: 'failed' }
    const state = await ctx.json()
    const prof = profile.ok ? await profile.json() : {}
    const meta = state?._meta || {}
    const ms = typeof meta.fix_time_ms === 'number' && meta.fix_time_ms > 0 ? meta.fix_time_ms : null
    return { state: 'ok', data: { place: state?.location || {}, source: meta.fix_source || 'unknown',
      fixAgeMin: ms ? Math.max(0, Math.round((Date.now() - ms) / 60000)) : null, timezone: prof?.timezone || state?.temporal?.timezone || null } }
  } catch {
    return { state: 'failed' }
  }
}

const button = 'min-h-[44px] px-4 rounded-lg border border-white/15 text-jarvis-text disabled:opacity-50'

function StatusFailed({ name, retry }: { name: string; retry: () => void }) {
  return (
    <section aria-label={name} className="mt-8 border border-white/10 rounded-xl p-4">
      <h2 className="text-lg font-medium text-jarvis-text">{name}</h2>
      <p role="alert" className="mt-1 text-red-300">{name}: couldn&apos;t check status.</p>
      <button className={`${button} mt-3`} onClick={retry}>Retry</button>
    </section>
  )
}

export default function SettingsPage() {
  const [portfolio, setPortfolio] = useState<Load<PortfolioStatus>>({ state: 'loading' })
  const [connections, setConnections] = useState<Load<Connections>>({ state: 'loading' })
  const [where, setWhere] = useState<Load<Where>>({ state: 'loading' })
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [conflicts, setConflicts] = useState<Conflict[] | null>(null)

  const loadPortfolio = useCallback(async () => setPortfolio(await load<PortfolioStatus>('/portfolio/status')), [])
  const loadConnections = useCallback(async () => {
    const r = await load<Connections>('/connections')
    setConnections(r.state === 'ok' && (!r.data.google?.configured || !Array.isArray(r.data.services)) ? { state: 'hidden' } : r)     // credentials not set on the server: nothing to offer yet
  }, [])

  const loadWhereNow = useCallback(async () => setWhere(await loadWhere()), [])

  useEffect(() => {
    loadWhereNow()
    loadPortfolio()
    loadConnections()
    const q = new URLSearchParams(window.location.search)
    const outcome = q.get('portfolio')
    if (outcome === 'connected') setMessage('Connected. The first sync is running; refresh in a moment.')
    if (outcome === 'declined') setMessage('You did not approve the connection, so nothing changed.')
    if (outcome === 'error') setMessage('The connection could not be completed. Try again.')
    const conn = q.get('connection')
    if (conn === 'connected') setMessage('Connected.')
    if (conn === 'declined') setMessage('You did not approve the connection, so nothing changed.')
    if (conn === 'error') setMessage(`The connection could not be completed${q.get('reason') ? `: ${q.get('reason')}` : '. Try again.'}`)
  }, [loadPortfolio, loadConnections, loadWhereNow])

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

  return (
    <div className="p-8 text-jarvis-muted max-w-xl">
      <Link href="/" className="inline-flex min-h-[44px] items-center text-jarvis-muted hover:text-jarvis-text">← Back to chat</Link>
      <h1 className="text-2xl font-semibold text-jarvis-text mb-2">Settings</h1>
      {message && <p role="status" className="mt-4 text-jarvis-text">{message}</p>}

      {where.state === 'failed' && <StatusFailed name="Location and time" retry={loadWhereNow} />}
      {where.state === 'ok' && (
        <section aria-labelledby="where-heading" className="mt-8 border border-white/10 rounded-xl p-4">
          <h2 id="where-heading" className="text-lg font-medium text-jarvis-text">Location and time</h2>
          <p className="mt-1">
            {[where.data.place.area, where.data.place.city, where.data.place.country].filter(Boolean).join(', ') || 'No location yet'}
            {where.data.fixAgeMin !== null && ` · fix ${where.data.fixAgeMin < 2 ? 'just now' : `${where.data.fixAgeMin} min ago`}`}
          </p>
          <p>Source: {SOURCE_TEXT[where.data.source] || 'unknown'}{where.data.fixAgeMin !== null && where.data.fixAgeMin > 15 ? '. This may be out of date: open the app with location on to refresh it.' : ''}</p>
          <p>Time zone: {where.data.timezone || 'not set'}</p>
        </section>
      )}

      {connections.state === 'failed' && <StatusFailed name="Connections" retry={loadConnections} />}
      {connections.state === 'ok' && (
        <section aria-labelledby="connections-heading" className="mt-8 border border-white/10 rounded-xl p-4">
          <h2 id="connections-heading" className="text-lg font-medium text-jarvis-text">Connections</h2>
          <p className="mt-1">Personal Google accounts only. Each service is connected separately and can be disconnected at any time.</p>
          <ul className="mt-3 space-y-3">
            {connections.data.services.map((s) => (
              <li key={s.provider} className="border border-white/10 rounded-lg p-3">
                <div className="text-jarvis-text">{s.label}</div>
                <div className="text-sm">
                  {s.status === 'connected' && `Connected${s.account_email ? ` as ${s.account_email}` : ''}`}
                  {s.status === 'needs_reconnect' && 'Needs to be reconnected'}
                  {s.status === 'not_connected' && `Not connected. JARVIS can then ${s.can}.`}
                </div>
                <div className="mt-2 flex flex-wrap gap-2">
                  {s.status !== 'connected' && (
                    <button className={button} disabled={busy} aria-label={`${s.status === 'needs_reconnect' ? 'Reconnect' : 'Connect'} ${s.label}`}
                      onClick={() => run(`/connections/${s.provider}/connect`, { method: 'POST' }, (b) => { window.location.href = b.url }, loadConnections)}>
                      {s.status === 'needs_reconnect' ? 'Reconnect' : 'Connect'}
                    </button>
                  )}
                  {s.status === 'connected' && (
                    <button className={button} disabled={busy} aria-label={`Disconnect ${s.label}`}
                      onClick={() => run(`/connections/${s.provider}`, { method: 'DELETE' }, undefined, loadConnections)}>
                      Disconnect
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {portfolio.state === 'failed' && <StatusFailed name="LivePortfolio" retry={loadPortfolio} />}
      {status && (
        <section aria-labelledby="portfolio-heading" className="mt-8 border border-white/10 rounded-xl p-4">
          <h2 id="portfolio-heading" className="text-lg font-medium text-jarvis-text">LivePortfolio</h2>
          <p className="mt-1">
            {status.connected
              ? `Connected${status.last_version ? ` · version ${status.last_version}` : ''}${status.last_synced_at ? ` · synced ${new Date(status.last_synced_at).toLocaleString()}` : ''}`
              : 'Not connected. JARVIS can then answer from your published portfolio and cite its version.'}
          </p>
          {status.last_error && <p role="alert" className="mt-1 text-red-300">Last sync problem: {status.last_error}</p>}

          <div className="mt-3 flex flex-wrap gap-2">
            {!status.connected && (
              <button className={button} disabled={busy} onClick={() => run('/portfolio/connect', { method: 'POST' }, (b) => { window.location.href = b.url })}>
                Connect LivePortfolio
              </button>
            )}
            {status.connected && (
              <>
                <button className={button} disabled={busy} onClick={() => run('/portfolio/sync', { method: 'POST' }, (b) => setMessage(b.status === 'error' ? `Sync failed: ${b.error}` : `Sync ${b.status}.`))}>
                  Sync now
                </button>
                <button className={button} disabled={busy} onClick={() => run('/portfolio/conflicts', undefined, (b) => setConflicts(b.conflicts || []))}>
                  Check for differences
                </button>
                <button className={button} disabled={busy} onClick={() => run('/portfolio/connection', { method: 'DELETE' }, () => setConflicts(null))}>
                  Disconnect
                </button>
              </>
            )}
          </div>

          {conflicts && (
            <div className="mt-4" aria-live="polite">
              {conflicts.length === 0 ? <p>No differences found between your memory and your portfolio.</p> : (
                <>
                  <p className="text-jarvis-text">Memory and portfolio disagree on {conflicts.length} thing{conflicts.length === 1 ? '' : 's'}. Nothing was changed. Tell JARVIS in chat which one is current.</p>
                  <ul className="mt-2 space-y-3">
                    {conflicts.map((c, i) => (
                      <li key={i} className="border border-white/10 rounded-lg p-3">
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
        </section>
      )}
    </div>
  )
}
