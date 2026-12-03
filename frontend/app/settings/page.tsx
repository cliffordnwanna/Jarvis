'use client'
// Settings. Phase 2 will add profile, location and nudge time; for now the one real section is LivePortfolio (shown only when the API has it switched on).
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

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const { data: { session } } = await supabase.auth.getSession()
  return fetch(`${JARVIS_URL}${path}`, { ...init, headers: { ...(init.headers || {}), Authorization: `Bearer ${session?.access_token || ''}` } })
}

const button = 'min-h-[44px] px-4 rounded-lg border border-white/15 text-jarvis-text disabled:opacity-50'

export default function SettingsPage() {
  const [status, setStatus] = useState<PortfolioStatus | null>(null)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [conflicts, setConflicts] = useState<Conflict[] | null>(null)

  const load = useCallback(async () => {
    try {
      const res = await call('/portfolio/status')
      setStatus(res.ok ? await res.json() : null)          // 404 = switched off on the server: the section stays hidden
    } catch {
      setStatus(null)
    }
  }, [])

  useEffect(() => {
    load()
    const outcome = new URLSearchParams(window.location.search).get('portfolio')
    if (outcome === 'connected') setMessage('Connected. The first sync is running; refresh in a moment.')
    if (outcome === 'declined') setMessage('You did not approve the connection, so nothing changed.')
    if (outcome === 'error') setMessage('The connection could not be completed. Try again.')
  }, [load])

  const run = async (path: string, init?: RequestInit, done?: (body: any) => void) => {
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
    load()
  }

  return (
    <div className="p-8 text-jarvis-muted max-w-xl">
      <h1 className="text-2xl font-semibold text-jarvis-text mb-2">Settings</h1>
      <p>Coming in Phase 2: profile, location, morning nudge time.</p>

      {status && (
        <section aria-labelledby="portfolio-heading" className="mt-8 border border-white/10 rounded-xl p-4">
          <h2 id="portfolio-heading" className="text-lg font-medium text-jarvis-text">LivePortfolio</h2>
          <p className="mt-1">
            {status.connected
              ? `Connected${status.last_version ? ` · version ${status.last_version}` : ''}${status.last_synced_at ? ` · synced ${new Date(status.last_synced_at).toLocaleString()}` : ''}`
              : 'Not connected. JARVIS can then answer from your published portfolio and cite its version.'}
          </p>
          {status.last_error && <p role="alert" className="mt-1 text-red-300">Last sync problem: {status.last_error}</p>}
          {message && <p role="status" className="mt-2 text-jarvis-text">{message}</p>}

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
