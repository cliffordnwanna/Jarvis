'use client'
// Settings (UI pass D): five sections, Profile, Connections, Notifications, Voice & dictation, About.
//   phone    /settings is the list of sections; /settings/<section> is one full screen with a sticky back header; a connection has its own screen
//   desktop  a 240px section list beside a pane of at most 640px; /settings shows Profile
// A feature is hidden only when the server says it is not offered (404 / not configured). Any other failure shows "couldn't check" with a
// Retry, so a broken call is never mistaken for a missing feature. Technical detail stays in the server logs.
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { ArrowLeft, Bell, ChevronLeft, Info, Mic, Plug, User } from 'lucide-react'
import { supabase } from '../../../lib/supabase'
import { locationLine } from '../../../lib/location-text'
import { countdown, parseLinkCode, parseLinkStatus, secondsLeft, type LinkCode, type LinkStatus } from '../../../lib/telegram-link'
import { backTarget, resolveSettings, SECTIONS, sectionLabel, type SectionId, type ServiceId, type SettingsPlace } from '../../../lib/settings-nav'
import { button, dangerText, Failed, Group, LinkRow, primaryButton, Row, SkeletonRows, SwitchRow, type DotKind } from '../../../components/settings/ui'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'
const DICTATION = ['1', 'true', 'on', 'yes'].includes((process.env.NEXT_PUBLIC_DICTATION || '').toLowerCase())
const DICTATION_KEY = 'jarvis_dictation_send'     // read by the chat page
const VERSION = (process.env.NEXT_PUBLIC_VERCEL_GIT_COMMIT_SHA || '').slice(0, 7) || 'development build'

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
// `upgrade`: the service is connected but this server now asks for one more permission (Drive v2: creating files), so one reconnect adds it.
type Service = { provider: string; label: string; can: string; status: DotKind; account_email: string | null; last_error: string | null; upgrade?: string | null }
// `notion` is present only when the server has NOTION_MCP=1.
type NotionStatus = { provider: 'notion'; label: string; status: DotKind; workspace: string | null; last_error?: string | null }
type Connections = { google: { configured: boolean }; services: Service[]; notion?: NotionStatus }
const notionDetail = (n: NotionStatus) => (n.status === 'connected' ? (n.workspace || 'Connected') : n.status === 'needs_reconnect' ? 'Reconnect needed' : 'Not connected')
type Place = { city?: string; area?: string; country?: string }
type Where = { place: Place; source: string; fixAgeMin: number | null; accuracyM: number | null }
type Load<T> = { state: 'loading' } | { state: 'hidden' } | { state: 'failed' } | { state: 'ok'; data: T }

const ICONS: Record<SectionId, ReactNode> = { profile: <User size={18} />, connections: <Plug size={18} />, notifications: <Bell size={18} />, voice: <Mic size={18} />, about: <Info size={18} /> }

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

const portfolioDot = (s: PortfolioStatus): DotKind => (s.connected ? 'connected' : s.needs_reconnect ? 'needs_reconnect' : 'not_connected')
const serviceDetail = (s: Service) => (s.status === 'connected' ? (s.account_email || 'Connected') : s.status === 'needs_reconnect' ? 'Reconnect needed' : 'Not connected')
const portfolioDetail = (s: PortfolioStatus) => (s.connected
  ? (s.last_error ? 'Sync failed, tap to retry' : `${s.last_version ? `Version ${s.last_version}` : 'Connected'}${s.last_synced_at ? ` · synced ${new Date(s.last_synced_at).toLocaleDateString()}` : ''}`)
  : s.needs_reconnect ? 'Reconnect needed' : 'Not connected')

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
    return <Row label="Telegram" dot="connected" detail={`Linked${status.linkedAt ? ` ${new Date(status.linkedAt).toLocaleDateString()}` : ''}`}
      action={<button className={button} disabled={busy} aria-label="Unlink Telegram" onClick={unlink}>Unlink</button>} />
  }
  return (
    <Row label="Telegram" dot="not_connected" detail={code ? undefined : expired ? 'That code expired.' : 'Not linked'}
      action={!code && <button className={button} disabled={busy} aria-label={expired ? 'Get a new code' : 'Link Telegram'} onClick={link}>{expired ? 'New code' : 'Link'}</button>}>
      {code && (
        <div className="mt-2 pb-2">
          <p className="text-sm text-jarvis-muted">{code.deepLink ? 'Tap Open Telegram, or send the code to ' : 'Send the code to '}{code.bot ? <span className="text-jarvis-text">@{code.bot}</span> : 'the JARVIS bot'}.</p>
          <p data-testid="telegram-code" className="mt-1 select-all font-mono text-title tracking-[0.2em] text-jarvis-text">{code.code}</p>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            {code.deepLink && <a href={code.deepLink} target="_blank" rel="noopener noreferrer" className={primaryButton}>Open Telegram</a>}
            <span data-testid="telegram-countdown" className="text-xs tabular-nums text-jarvis-muted" aria-live="off">Expires in {countdown(left)}</span>
          </div>
        </div>
      )}
    </Row>
  )
}

export default function SettingsPage({ params }: { params: { path?: string[] } }) {
  const router = useRouter()
  const place: SettingsPlace = resolveSettings(params.path || [])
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

  // Sign out ends the session on the server. If that call fails (offline, server down) supabase-js keeps the local session, and /login
  // would send the owner straight back in; so the stored session is removed here as well, then the page reloads at /login.
  const signOut = async () => {
    setBusy(true)
    let failed = false
    try { failed = !!(await supabase.auth.signOut()).error } catch { failed = true }
    if (failed) {
      try { for (const key of Object.keys(localStorage)) if (/^sb-.+-auth-token$/.test(key)) localStorage.removeItem(key) } catch {}
      window.location.replace('/login')
      return
    }
    router.replace('/login')
  }

  const status = portfolio.state === 'ok' ? portfolio.data : null
  const showConnections = connections.state !== 'hidden' || portfolio.state !== 'hidden'
  const visibleSections = SECTIONS.filter(s => s.id !== 'connections' || showConnections)
  // Desktop shows a pane even at /settings: Profile. A hidden section's address shows the list (phone) or Profile (desktop).
  const section: SectionId | null = place.section && visibleSections.some(s => s.id === place.section) ? place.section : null
  const paneSection: SectionId = section || 'profile'
  const back = backTarget({ section, service: section ? place.service : null })
  const service = section === 'connections' ? place.service : null

  // ---------- sections ----------
  const profile = (
    <>
      <Group title="Name">
        {profileFailed && <Failed what="Name" retry={loadProfile} />}
        {!profileFailed && savedName === null && <SkeletonRows />}
        {!profileFailed && savedName !== null && (
          <div className="px-4 py-1">
            <label htmlFor="display-name" className="sr-only">What JARVIS should call you</label>
            <input id="display-name" value={name} maxLength={60} placeholder="What JARVIS should call you" enterKeyHint="done"
              onChange={(e) => setName(e.target.value)} onBlur={(e) => void saveName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
              className="min-h-12 w-full rounded-lg bg-transparent text-base text-jarvis-text outline-none placeholder:text-jarvis-muted" />
            {status?.suggested_name && status.suggested_name !== name.trim() && (
              <button className="min-h-11 text-sm text-jarvis-link hover:underline" onClick={() => { setName(status.suggested_name || ''); void saveName(status.suggested_name || '') }}>
                Use &ldquo;{status.suggested_name}&rdquo; from LivePortfolio
              </button>
            )}
          </div>
        )}
      </Group>
      <Group title="Location" note="JARVIS uses this for weather, travel times and nearby places.">
        {where.state === 'loading' && <SkeletonRows />}
        {where.state === 'failed' && <Failed what="Location" retry={loadWhereNow} />}
        {where.state === 'ok' && (
          <p className="min-h-14 px-4 py-4 text-base text-jarvis-text">
            {locationLine({ ...where.data.place, source: where.data.source, fixAgeMin: where.data.fixAgeMin, accuracyM: where.data.accuracyM })}
          </p>
        )}
      </Group>
    </>
  )

  const connectionsList = (
    <Group note="Personal Google accounts only.">
      {connections.state === 'loading' && <SkeletonRows count={3} />}
      {connections.state === 'failed' && <Failed what="Google connections" retry={loadConnections} />}
      {connections.state === 'ok' && connections.data.services.map((s) => (
        <LinkRow key={s.provider} href={`/settings/connections/${s.provider}`} label={s.label} dot={s.status} detail={serviceDetail(s)} />
      ))}
      {connections.state === 'ok' && connections.data.notion && (
        <LinkRow href="/settings/connections/notion" label="Notion" dot={connections.data.notion.status} detail={notionDetail(connections.data.notion)} />
      )}
      {portfolio.state === 'loading' && <SkeletonRows />}
      {portfolio.state === 'failed' && <Failed what="LivePortfolio" retry={loadPortfolio} />}
      {status && <LinkRow href="/settings/connections/portfolio" label="LivePortfolio" dot={portfolioDot(status)} detail={portfolioDetail(status)} />}
    </Group>
  )

  const googleService = service && service !== 'portfolio' && service !== 'notion' && connections.state === 'ok' ? connections.data.services.find(s => s.provider === service) : null
  const serviceScreen = (() => {
    if (service === 'notion') {
      if (connections.state === 'loading') return <Group><SkeletonRows count={2} /></Group>
      if (connections.state === 'failed') return <Group><Failed what="Notion" retry={loadConnections} /></Group>
      const n = connections.state === 'ok' ? connections.data.notion : undefined
      if (!n) return <p className="text-sm text-jarvis-muted">Notion isn&apos;t available.</p>
      const verb = n.status === 'needs_reconnect' ? 'Reconnect' : 'Connect'
      return (
        <>
          <Group note="Notes go to the JARVIS Notes database under your JARVIS page. JARVIS asks before it saves or changes a note. Personal workspaces only.">
            <Row label="Notion" dot={n.status} detail={notionDetail(n)}
              action={n.status !== 'connected' && (
                <button className={primaryButton} disabled={busy} aria-label={`${verb} Notion`}
                  onClick={() => run('/connections/notion/connect', { method: 'POST' }, (b) => { window.location.href = b.url }, loadConnections)}>{verb}</button>
              )} />
          </Group>
          {n.status === 'connected' && (
            <div className="mt-6 px-1">
              <button className={dangerText} disabled={busy} aria-label="Disconnect Notion"
                onClick={() => run('/connections/notion', { method: 'DELETE' }, undefined, loadConnections)}>Disconnect Notion</button>
            </div>
          )}
        </>
      )
    }
    if (service === 'portfolio') {
      if (portfolio.state === 'loading') return <Group><SkeletonRows count={2} /></Group>
      if (portfolio.state === 'failed') return <Group><Failed what="LivePortfolio" retry={loadPortfolio} /></Group>
      if (!status) return <p className="text-sm text-jarvis-muted">LivePortfolio isn&apos;t available.</p>
      const syncFailed = !!status.last_error
      return (
        <>
          <Group>
            <Row label="LivePortfolio" dot={portfolioDot(status)} detail={portfolioDetail(status)}
              action={status.connected ? (
                <button className={button} disabled={busy} aria-label="Sync LivePortfolio"
                  onClick={() => run('/portfolio/sync', { method: 'POST' }, (b) => setMessage(b.status === 'error' ? 'Sync failed, tap to retry' : `Sync ${b.status}.`))}>
                  {syncFailed ? 'Retry' : 'Sync'}
                </button>
              ) : (
                <button className={primaryButton} disabled={busy} aria-label={status.needs_reconnect ? 'Reconnect LivePortfolio' : 'Connect LivePortfolio'}
                  onClick={() => run('/portfolio/connect', { method: 'POST' }, (b) => { window.location.href = b.url })}>{status.needs_reconnect ? 'Reconnect' : 'Connect'}</button>
              )} />
            {status.connected && status.chunks > 0 && <Row label="Facts read" detail={`${status.chunks} sections of your portfolio`} />}
          </Group>
          {status.connected && (
            <Group title="Differences" note="Compares your portfolio with what JARVIS remembers. Nothing is changed.">
              <Row label="Memory vs portfolio" action={
                <button className={button} disabled={busy} onClick={() => run('/portfolio/conflicts', undefined, (b) => setConflicts(b.conflicts || []))}>Check for differences</button>
              } />
              {conflicts && (
                <div className="px-4 py-3 text-sm text-jarvis-muted" aria-live="polite">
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
            </Group>
          )}
          {status.connected && (
            <div className="mt-6 px-1">
              <button className={dangerText} disabled={busy} aria-label="Disconnect LivePortfolio"
                onClick={() => run('/portfolio/connection', { method: 'DELETE' }, () => setConflicts(null))}>Disconnect LivePortfolio</button>
            </div>
          )}
        </>
      )
    }
    if (connections.state === 'loading') return <Group><SkeletonRows count={2} /></Group>
    if (connections.state === 'failed') return <Group><Failed what="Google connections" retry={loadConnections} /></Group>
    if (!googleService) return <p className="text-sm text-jarvis-muted">This connection isn&apos;t available.</p>
    const s = googleService
    return (
      <>
        <Group note={s.can && s.can.length > 2 ? s.can : undefined}>
          <Row label={s.label} dot={s.status} detail={serviceDetail(s)}
            action={s.status !== 'connected' && (
              <button className={primaryButton} disabled={busy} aria-label={`${s.status === 'needs_reconnect' ? 'Reconnect' : 'Connect'} ${s.label}`}
                onClick={() => run(`/connections/${s.provider}/connect`, { method: 'POST' }, (b) => { window.location.href = b.url }, loadConnections)}>
                {s.status === 'needs_reconnect' ? 'Reconnect' : 'Connect'}
              </button>
            )} />
          {s.status === 'connected' && s.upgrade && (
            <Row label={s.upgrade} detail="Adds permission for files JARVIS creates only"
              action={
                <button className={primaryButton} disabled={busy} aria-label={`Reconnect ${s.label} to allow creating files`}
                  onClick={() => run(`/connections/${s.provider}/connect`, { method: 'POST' }, (b) => { window.location.href = b.url }, loadConnections)}>
                  Reconnect
                </button>
              } />
          )}
        </Group>
        {s.status === 'connected' && (
          <div className="mt-6 px-1">
            <button className={dangerText} disabled={busy} aria-label={`Disconnect ${s.label}`}
              onClick={() => run(`/connections/${s.provider}`, { method: 'DELETE' }, undefined, loadConnections)}>Disconnect {s.label}</button>
          </div>
        )}
      </>
    )
  })()

  const notifications = (
    <>
      {(telegram.state === 'ok' || telegram.state === 'failed' || telegram.state === 'loading') && (
        <Group title="Telegram" note="JARVIS sends reminders, nudges and your morning briefing to your linked chat, in full.">
          {telegram.state === 'loading' && <SkeletonRows />}
          {telegram.state === 'failed' && <Failed what="Telegram" retry={() => void loadTelegram()} />}
          {telegram.state === 'ok' && <TelegramRow status={telegram.data} reload={loadTelegram} say={say} />}
        </Group>
      )}
      <Group title="Delivery" note="Set by JARVIS. Reminders you set yourself and failure alerts always come through.">
        <Row label="Morning briefing" detail="Arrives at 06:30, when quiet hours end" />
        <Row label="Quiet hours" detail="22:00 – 06:30" />
        <Row label="Daily limit" detail="8 messages a day" />
      </Group>
    </>
  )

  const voice = (
    <Group title="Dictation" note={DICTATION ? 'Off: a dictated message waits in the box so you can check it first.' : undefined}>
      {DICTATION
        ? <SwitchRow label="Send dictated messages immediately" checked={sendDictated} onChange={toggleDictated} />
        : <Row label="Dictation" detail="Not turned on in this version" />}
    </Group>
  )

  const about = (
    <>
      <Group>
        <Row label="JARVIS" detail="Your personal AI" />
        <Row label="Version" detail={VERSION} />
      </Group>
      <div className="mt-6 px-1">
        <button className={dangerText} disabled={busy} onClick={() => void signOut()}>Sign out</button>
      </div>
    </>
  )

  const body: Record<SectionId, ReactNode> = { profile, connections: service ? serviceScreen : connectionsList, notifications, voice, about }
  const paneTitle = service ? (service === 'portfolio' ? 'LivePortfolio' : service === 'notion' ? 'Notion' : googleService?.label || 'Connection') : sectionLabel(paneSection)

  return (
    <div className="fixed inset-0 flex flex-col bg-jarvis-bg text-jarvis-text">
      {/* Top bar. Phone inside a section: a back button to the level above and the section's name. Otherwise: back to chat + Settings. */}
      <header className="sticky top-0 z-10 shrink-0 border-b border-jarvis-border bg-jarvis-surface pt-[env(safe-area-inset-top)] pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)]">
        <div className="flex min-h-14 items-center gap-2 px-2">
          {back && (
            <Link href={back.href} aria-label={`Back to ${back.label}`} className="flex min-h-11 items-center gap-1 rounded-lg pr-3 text-jarvis-link hover:bg-jarvis-raised md:hidden">
              <ChevronLeft size={20} aria-hidden="true" />{back.label}
            </Link>
          )}
          <Link href="/" className={`${back ? 'hidden md:flex' : 'flex'} min-h-11 items-center gap-2 rounded-lg px-2 text-sm text-jarvis-muted hover:bg-jarvis-raised hover:text-jarvis-text`}>
            <ArrowLeft size={18} aria-hidden="true" />Back to chat
          </Link>
          <h1 className={`${back ? 'hidden md:block' : ''} text-lg font-semibold`}>Settings</h1>
          {back && <p aria-hidden="true" className="flex-1 truncate pr-12 text-center text-base font-semibold md:hidden">{paneTitle}</p>}
        </div>
      </header>

      {message && <p role="status" className="shrink-0 border-b border-jarvis-border bg-jarvis-raised px-4 py-3 text-sm text-jarvis-text">{message}</p>}

      <div className="flex min-h-0 flex-1">
        {/* Section list: the whole screen on a phone at /settings; a 240px column on desktop. */}
        <nav aria-label="Settings sections" className={`${section ? 'hidden' : 'block'} w-full overflow-y-auto p-4 md:block md:w-60 md:shrink-0 md:border-r md:border-jarvis-border md:p-2`}>
          <div className="md:hidden">
            <Group>
              {visibleSections.map(s => <LinkRow key={s.id} href={`/settings/${s.id}`} icon={ICONS[s.id]} label={s.label} />)}
            </Group>
          </div>
          <ul className="hidden md:block">
            {visibleSections.map(s => (
              <li key={s.id}>
                <Link href={`/settings/${s.id}`} aria-current={paneSection === s.id ? 'page' : undefined}
                  className={`flex min-h-11 items-center gap-3 rounded-lg px-3 text-sm transition-colors ${paneSection === s.id ? 'bg-jarvis-raised text-jarvis-text' : 'text-jarvis-muted hover:bg-jarvis-raised hover:text-jarvis-text'}`}>
                  <span aria-hidden="true">{ICONS[s.id]}</span>{s.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>

        {/* The section: full screen on a phone; the pane on desktop. */}
        <main data-testid="settings-scroll" className={`${section ? 'block' : 'hidden'} min-w-0 flex-1 overflow-y-auto overscroll-contain md:block`}>
          <div className="mx-auto max-w-[640px] px-4 pt-6 pb-[max(64px,calc(env(safe-area-inset-bottom)+40px))] md:px-8">
            {service && (
              <Link href="/settings/connections" className="mb-2 hidden min-h-11 items-center gap-1 text-sm text-jarvis-link hover:underline md:inline-flex">
                <ChevronLeft size={16} aria-hidden="true" />Connections
              </Link>
            )}
            <h2 className="mb-6 hidden text-title md:block">{paneTitle}</h2>
            {body[paneSection]}
          </div>
        </main>
      </div>
    </div>
  )
}
