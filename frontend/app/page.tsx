'use client'

import { useState, useEffect, useCallback, useRef } from 'react'
import { useRouter } from 'next/navigation'
import { NudgePanel } from '@/components/NudgePanel'
import { VoiceMode } from '@/components/VoiceMode'
import { MapWidget } from '@/components/MapWidget'
import { collectSensors } from '@/lib/sensors'
import { supabase } from '@/lib/supabase'
import { api } from '@/lib/api'
import { AccountScope, restoreAccountThread, threadStorageKey } from '@/lib/account-session'
import type { AccountSnapshot } from '@/lib/account-session'
import type { Session } from '@supabase/supabase-js'
import type { Nudge, WorldState, Message } from '@/types'
import { Send, Mic, Bell, Plus, MessageSquare, Radio, Square } from 'lucide-react'
import { DictationButton } from '@/components/DictationButton'
import { ReadAloudButton } from '@/components/ReadAloudButton'
import { flagOn } from '@/lib/dictation'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'
// Off unless set to 1 at build time. Off = the composer mic still opens live voice, exactly as before.
const DICTATION = flagOn(process.env.NEXT_PUBLIC_DICTATION)
const READ_ALOUD = flagOn(process.env.NEXT_PUBLIC_READ_ALOUD)

interface ConversationSummary {
  id: string
  title: string | null
  created_at: string
  last_message_at: string
}

export default function HomePage() {
  const router = useRouter()
  const [panelOpen, setPanelOpen] = useState(false)
  const [nudges, setNudges] = useState<Nudge[]>([])
  const [worldState, setWorldState] = useState<WorldState | null>(null)
  const [voiceActive, setVoiceActive] = useState(false)
  const [userToken, setUserToken] = useState<string | null>(null)
  const [accountId, setAccountId] = useState<string | null>(null)
  const [requestError, setRequestError] = useState<string | null>(null)
  const [authChecked, setAuthChecked] = useState(false)
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState('')
  const [partialVoiceTranscript, setPartialVoiceTranscript] = useState('')
  const [failedText, setFailedText] = useState<string | null>(null)        // the text of a send that failed, offered for Retry
  const [online, setOnline] = useState(true)
  const [syncStatus, setSyncStatus] = useState<'idle' | 'working' | 'done' | 'failed'>('idle')
  // "Send immediately": a dictated message is sent without review. Off by default; remembered in this browser only.
  const [sendDictated, setSendDictated] = useState(false)
  useEffect(() => {
    try { setSendDictated(window.localStorage.getItem('jarvis_dictation_send') === '1') } catch {}
  }, [])
  const toggleSendDictated = (on: boolean) => {
    setSendDictated(on)
    try { window.localStorage.setItem('jarvis_dictation_send', on ? '1' : '0') } catch {}
  }
  const [streaming, setStreaming] = useState(false)
  const [locationPermission, setLocationPermission] = useState<'granted' | 'denied' | 'prompt' | 'unknown'>('unknown')
  const [activeTimer, setActiveTimer] = useState<{ label: string; seconds: number; msgIndex: number } | null>(null)
  const [activeMap, setActiveMap] = useState<{
    type: 'places' | 'route'
    title: string
    places?: Array<{ name: string; lat: number; lng: number; type?: string }>
    route?: { from: { lat: number; lng: number; label: string }; to: { lat: number; lng: number; label: string } }
    userLat?: number
    userLng?: number
    msgIndex: number
  } | null>(null)
  const [currentTime, setCurrentTime] = useState<string>('')
  const [contextReady, setContextReady] = useState(false)
  const [userName, setUserName] = useState<string>('')
  const [threadId, setThreadId] = useState<string | null>(null)
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const accountScope = useRef(new AccountScope())
  const threadRef = useRef<string | null>(null)
  const streamAbort = useRef<AbortController | null>(null)

  const getToken = async (): Promise<string | null> => {
    const owner = accountScope.current.snapshot()
    const { data: { session } } = await supabase.auth.getSession()
    if (!accountScope.current.isCurrent(owner) || session?.user.id !== owner.userId) return null
    return session?.access_token || null
  }

  const checkOnboarding = useCallback(async (token: string, owner: AccountSnapshot) => {
    try {
      const res = await fetch(`${JARVIS_URL}/users/profile`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (res.ok) {
        const profile = await res.json()
        if (!accountScope.current.isCurrent(owner)) return false
        if (!profile.display_name) {
          router.push('/onboarding')
          return false
        }
        setUserName(profile.display_name)
      }
    } catch (e) {
      console.log('[onboarding] check failed, proceeding:', e)
    }
    return true
  }, [router])

  useEffect(() => {
    // Registers the existing public/sw.js stub (currently a safe pass-
    // through, no caching/offline behavior yet -- "Phase 2" per its own
    // comment). Having ANY registered service worker is one of Chrome/
    // Android's PWA installability criteria, so this turns "Add to Home
    // Screen" into a real install rather than just a bookmark shortcut.
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js').catch(() => {})
    }
  }, [])

  useEffect(() => {
    let active = true
    let authEventSeen = false
    const applySession = async (session: Session | null) => {
      if (!active) return
      const userId = session?.user.id || null
      if (accountScope.current.change(userId)) {
        streamAbort.current?.abort()
        threadRef.current = null
        setVoiceActive(false)
        setUserToken(null)
        setThreadId(null)
        setMessages([])
        setConversations([])
        setPartialVoiceTranscript('')
        setInput('')
        setNudges([])
        setWorldState(null)
        setUserName('')
        setActiveTimer(null)
        setActiveMap(null)
        setStreaming(false)
        setContextReady(false)
        setRequestError(null)
        setPanelOpen(false)
        setSidebarOpen(false)
        setAccountId(userId)
      }
      const owner = accountScope.current.snapshot()
      if (!session) { setAuthChecked(true); router.push('/login'); return }
      const ok = await checkOnboarding(session.access_token, owner)
      if (!active || !accountScope.current.isCurrent(owner)) return
      if (ok) setUserToken(session.access_token)
      setAuthChecked(true)
    }
    supabase.auth.getSession().then(({ data: { session } }) => {
      if (!authEventSeen) void applySession(session)
    })
    const { data: { subscription } } = supabase.auth.onAuthStateChange((_, session) => {
      authEventSeen = true
      void applySession(session)
    })
    return () => { active = false; streamAbort.current?.abort(); subscription.unsubscribe() }
  }, [router, checkOnboarding])

  const loadConversationMessages = useCallback(async (id: string) => {
    const owner = accountScope.current.snapshot()
    try {
      const data = await api.conversations.messages(id)
      if (!accountScope.current.isCurrent(owner) || threadRef.current !== id) return
      if (data.messages?.length > 0) {
        setMessages(data.messages.map((m: { role: string; content: string }) => ({
          role: m.role, content: m.content,
        })))
      } else {
        setMessages([])
      }
    } catch {
      if (accountScope.current.isCurrent(owner) && threadRef.current === id) setRequestError('Could not load this conversation.')
    }
  }, [])

  const refreshConversations = useCallback(async () => {
    const owner = accountScope.current.snapshot()
    try {
      const list = await api.conversations.list()
      if (!accountScope.current.isCurrent(owner)) return
      if (Array.isArray(list)) setConversations(list)
    } catch {
      if (accountScope.current.isCurrent(owner)) setRequestError('Could not load conversations.')
    }
  }, [])

  // On first auth, resume the last thread (or start a fresh one) and
  // restore its message history — this is what fixes "dies on refresh"
  useEffect(() => {
    if (!userToken || !accountId || threadId) return
    const owner = accountScope.current.snapshot()
    let cancelled = false
    const restore = async () => {
      try {
        const stored = await restoreAccountThread(localStorage, accountId, async (id) => {
          const response = await fetch(`${JARVIS_URL}/conversations/${id}`, { headers: { Authorization: `Bearer ${userToken}` } })
          if (response.status === 404) return false
          if (!response.ok) throw new Error('Conversation verification failed')
          return true
        })
        if (cancelled || !accountScope.current.isCurrent(owner)) return
        const id = stored || crypto.randomUUID()
        localStorage.setItem(threadStorageKey(accountId), id)
        threadRef.current = id
        setThreadId(id)
        if (stored) void loadConversationMessages(id)
        void refreshConversations()
      } catch {
        if (!cancelled && accountScope.current.isCurrent(owner)) setRequestError('Could not restore your conversation. Retry or start a new chat.')
      }
    }
    void restore()
    return () => { cancelled = true }
  }, [userToken, accountId, threadId, loadConversationMessages, refreshConversations])

  const startNewConversation = useCallback(() => {
    if (!accountId) return
    streamAbort.current?.abort()
    setStreaming(false)
    setVoiceActive(false)
    const id = crypto.randomUUID()
    localStorage.setItem(threadStorageKey(accountId), id)
    threadRef.current = id
    setThreadId(id)
    setMessages([])
    setPartialVoiceTranscript('')
    setActiveTimer(null)
    setActiveMap(null)
    setRequestError(null)
    setSidebarOpen(false)
    refreshConversations()
  }, [accountId, refreshConversations])

  const switchConversation = useCallback((id: string) => {
    if (!accountId) return
    streamAbort.current?.abort()
    setStreaming(false)
    setVoiceActive(false)
    localStorage.setItem(threadStorageKey(accountId), id)
    threadRef.current = id
    setThreadId(id)
    setMessages([])
    setPartialVoiceTranscript('')
    setActiveTimer(null)
    setActiveMap(null)
    loadConversationMessages(id)
    setSidebarOpen(false)
  }, [accountId, loadConversationMessages])

  useEffect(() => {
    if (!navigator.permissions) {
      setLocationPermission('unknown')
      return
    }
    navigator.permissions.query({ name: 'geolocation' as PermissionName }).then((result) => {
      setLocationPermission(result.state as 'granted' | 'denied' | 'prompt')
      result.onchange = () => setLocationPermission(result.state as 'granted' | 'denied' | 'prompt')
    })
  }, [])

  const refreshNudges = useCallback(async () => {
    const owner = accountScope.current.snapshot()
    try {
      const token = await getToken()
      if (!token) return
      const res = await fetch(`${JARVIS_URL}/nudges`, { headers: { Authorization: `Bearer ${token}` } })
      if (res.ok) {
        const data = await res.json()
        if (accountScope.current.isCurrent(owner)) setNudges(data)
      }
    } catch (_) {}
  }, [])

  const refreshContext = useCallback(async () => {
    const owner = accountScope.current.snapshot()
    try {
      const token = await getToken()
      if (!token) return
      const sensors = await collectSensors()
      if (!accountScope.current.isCurrent(owner)) return
      const res = await fetch(`${JARVIS_URL}/context/update`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(sensors),
      })
      if (res.ok) {
        const stateRes = await fetch(`${JARVIS_URL}/world-state`, { headers: { Authorization: `Bearer ${token}` } })
        if (stateRes.ok) {
          const state = await stateRes.json()
          if (accountScope.current.isCurrent(owner)) setWorldState(state)
        }
      }
      if (!accountScope.current.isCurrent(owner)) return
      await refreshNudges()
    } catch (e) {
      console.error('[context] error:', e)
    }
  }, [refreshNudges])

  // Bootstrap location once on auth — checks permission state before deciding whether to ask
  useEffect(() => {
    if (!userToken) return
    const owner = accountScope.current.snapshot()
    const markReady = () => {
      if (accountScope.current.isCurrent(owner)) setContextReady(true)
    }

    const bootstrapLocation = async () => {
      if (navigator.permissions) {
        try {
          const result = await navigator.permissions.query({ name: 'geolocation' as PermissionName })

          if (result.state === 'granted') {
            // Already granted — silent read, no dialog ever shown
            navigator.geolocation.getCurrentPosition(
              (pos) => {
                localStorage.setItem('jarvis_last_gps', JSON.stringify({
                  lat: pos.coords.latitude,
                  lng: pos.coords.longitude,
                }))
              },
              () => {} // silent fail — sensors.ts will use cached coords
            )
            await refreshContext()
            markReady()
            return
          }

          if (result.state === 'denied') {
            // Explicitly denied — never ask again, use cached/default
            setLocationPermission('denied')
            await refreshContext()
            markReady()
            return
          }

          // 'prompt' — first time, ask exactly once
          navigator.geolocation.getCurrentPosition(
            async (pos) => {
              localStorage.setItem('jarvis_last_gps', JSON.stringify({
                lat: pos.coords.latitude,
                lng: pos.coords.longitude,
              }))
              setLocationPermission('granted')
              await refreshContext()
              markReady()
            },
            async () => {
              setLocationPermission('denied')
              await refreshContext()
              markReady()
            },
            { timeout: 10000, maximumAge: 0, enableHighAccuracy: false }
          )

          // Adapt if user changes permission in browser settings later
          result.onchange = () => {
            setLocationPermission(result.state as 'granted' | 'denied' | 'prompt')
            if (result.state === 'granted') refreshContext()
          }
        } catch {
          // permissions API not supported — just try once, browser decides
          navigator.geolocation.getCurrentPosition(
            async (pos) => {
              localStorage.setItem('jarvis_last_gps', JSON.stringify({
                lat: pos.coords.latitude,
                lng: pos.coords.longitude,
              }))
              await refreshContext()
              markReady()
            },
            async () => {
              await refreshContext()
              markReady()
            }
          )
        }
      } else {
        // No permissions API (older browsers) — just refresh with whatever we have
        await refreshContext()
        markReady()
      }
    }

    bootstrapLocation()

    // Sync every 5 minutes — no permission dialog, reads from cache
    const interval = setInterval(() => refreshContext(), 5 * 60 * 1000)
    return () => clearInterval(interval)
  }, [userToken]) // eslint-disable-line react-hooks/exhaustive-deps

  const syncLocation = useCallback(async () => {
    const owner = accountScope.current.snapshot()
    const finish = (status: 'done' | 'failed') => {
      setSyncStatus(status)
      setTimeout(() => setSyncStatus('idle'), 2500)
    }
    setSyncStatus('working')
    const token = await getToken()
    if (!token) { finish('failed'); return }
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        if (!accountScope.current.isCurrent(owner)) return
        try {
          const payload = {
            lat: pos.coords.latitude,
            lng: pos.coords.longitude,
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
            location_accurate: true,
          }
          const res = await fetch(`${JARVIS_URL}/context/update`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
            body: JSON.stringify(payload),
          })
          if (!res.ok) { finish('failed'); return }
          const stateRes = await fetch(`${JARVIS_URL}/world-state`, { headers: { Authorization: `Bearer ${token}` } })
          if (stateRes.ok) {
            const state = await stateRes.json()
            if (accountScope.current.isCurrent(owner)) setWorldState(state)
          }
          finish(stateRes.ok ? 'done' : 'failed')
        } catch {
          finish('failed')
        }
      },
      (err) => {
        console.warn('[syncLocation] geolocation error:', err.message)
        finish('failed')
      }
    )
  }, [])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  // The user's own timezone: from the world state when known, else the browser's. (This was hardcoded to one city.)
  const userTz = worldState?.temporal?.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'

  useEffect(() => {
    const updateClock = () => {
      setCurrentTime(new Date().toLocaleTimeString('en-US', {
        hour: '2-digit', minute: '2-digit', hour12: true,
        timeZone: userTz,
      }))
    }
    updateClock()
    const interval = setInterval(updateClock, 1000)
    return () => clearInterval(interval)
  }, [userTz])

  useEffect(() => {
    const update = () => setOnline(navigator.onLine)
    update()
    window.addEventListener('online', update)
    window.addEventListener('offline', update)
    return () => { window.removeEventListener('online', update); window.removeEventListener('offline', update) }
  }, [])

  const handleTimerFromResponse = useCallback((response: string, msgIndex: number) => {
    // __TIMER__:seconds:label — primary format from create_timer tool
    let m = response.match(/__TIMER__:(\d+(?:\.\d+)?):([^_\n]+)/)
    if (m) {
      const seconds = Math.round(parseFloat(m[1]))
      const label = m[2].trim()
      setActiveTimer({ seconds, label, msgIndex })
      if ('Notification' in window && Notification.permission === 'default') {
        Notification.requestPermission()
      }
      return
    }
    // [TIMER:minutes:label] — legacy fallback, convert minutes → seconds
    m = response.match(/\[TIMER:(\d+(?:\.\d+)?):([^\]]+)\]/)
    if (m) {
      const seconds = Math.round(parseFloat(m[1]) * 60)
      const label = m[2].trim()
      setActiveTimer({ seconds, label, msgIndex })
      if ('Notification' in window && Notification.permission === 'default') {
        Notification.requestPermission()
      }
    }
  }, [])

  const handleMapFromResponse = useCallback((response: string, msgIndex: number) => {
    const placesMatch = response.match(/__MAP_PLACES__:(\[[\s\S]+?\])(?:\n|$)/)
    if (placesMatch) {
      try {
        const places = JSON.parse(placesMatch[1])
        setActiveMap({
          type: 'places',
          title: 'Nearby places',
          places,
          userLat: worldState?.location?.lat,
          userLng: worldState?.location?.lng,
          msgIndex,
        })
        return
      } catch {}
    }
    const routeMatch = response.match(/__MAP_ROUTE__:(\{[\s\S]+?\})(?:\n|$)/)
    if (routeMatch) {
      try {
        const route = JSON.parse(routeMatch[1])
        setActiveMap({
          type: 'route',
          title: route.title || 'Directions',
          route,
          userLat: worldState?.location?.lat,
          userLng: worldState?.location?.lng,
          msgIndex,
        })
      } catch {}
    }
  }, [worldState])

  const sendMessage = useCallback(async (overrideInput?: string) => {
    const text = (overrideInput ?? input).trim()
    if (!text || streaming || !userToken || !threadId) return
    const owner = accountScope.current.snapshot()
    const isCurrent = () => accountScope.current.isCurrent(owner) && threadRef.current === threadId

    // First message after page load — ensure world state is posted before the agent reads it
    if (!contextReady) {
      await refreshContext()
      if (!isCurrent()) return
      setContextReady(true)
    }

    const baseCount = messages.length
    let receivedAny = false
    setFailedText(null)
    const userMsg: Message = { role: 'user', content: text }
    setMessages(prev => [...prev, userMsg])
    setInput('')
    setStreaming(true)
    setRequestError(null)

    const controller = new AbortController()
    streamAbort.current = controller

    try {
      const token = await getToken()
      if (!isCurrent()) return
      if (!token) throw new Error('No auth token')
      const res = await fetch(`${JARVIS_URL}/agent`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ messages: [userMsg], thread_id: threadId }),
        signal: controller.signal,
      })

      if (!res.ok || !res.body) throw new Error('Agent error')

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let assistantContent = ''
      let buffer = ''
      let completed = false
      let streamFailed = false

      const processSseLine = (line: string) => {
        if (!isCurrent()) return
        if (line.trimEnd() === 'data: [DONE]') { completed = true; return }
        if (line.startsWith('data: ') && line !== 'data: [DONE]') {
          try {
            const data = JSON.parse(line.slice(6))
            if (data.error) { streamFailed = true; setRequestError(data.error) }
            if (data.memory_status === 'failed') setRequestError('The conversation was saved, but long-term memory storage failed.')
            if (data.content) {
              receivedAny = true
              assistantContent += data.content
              setMessages(prev => {
                const updated = [...prev]
                updated[updated.length - 1] = { role: 'assistant', content: assistantContent }
                return updated
              })
            }
          } catch (_) {}
        }
      }

      setMessages(prev => [...prev, { role: 'assistant', content: '' }])

      while (true) {
        const { done, value } = await reader.read()
        if (!isCurrent()) { await reader.cancel(); return }
        if (done) {
          buffer += decoder.decode()
          if (buffer) processSseLine(buffer)
          break
        }
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() ?? ''
        for (const line of lines) processSseLine(line)
      }

      if (!completed && !streamFailed) throw new Error('Stream ended before completion')

      // After stream ends — handle timer, map, clean sentinels
      if (assistantContent) {
        // messages (stale closure) has N items before this sendMessage call.
        // We added userMsg (+1) then the assistant placeholder (+1), so
        // the assistant message sits at index N+1.
        const msgIdx = messages.length + 1
        handleTimerFromResponse(assistantContent, msgIdx)
        handleMapFromResponse(assistantContent, msgIdx)
        const cleaned = assistantContent
          .replace(/\s*__TIMER__:\d+(?:\.\d+)?:[^\n]+/gm, '')
          .replace(/\s*__MAP_PLACES__:\[[\s\S]+?\](?:\n|$)/gm, '')
          .replace(/\s*__MAP_ROUTE__:\{[\s\S]+?\}(?:\n|$)/gm, '')
          .trim()
        if (cleaned !== assistantContent) {
          setMessages(prev => {
            const updated = [...prev]
            updated[updated.length - 1] = { role: 'assistant', content: cleaned }
            return updated
          })
        }
      }
      refreshConversations()
      // Title generation runs fire-and-forget on the backend after the
      // response — it's rarely ready by the time the stream ends, so a
      // second refresh shortly after catches the generated title.
      setTimeout(() => { if (isCurrent()) void refreshConversations() }, 3000)
    } catch {
      if (isCurrent()) {
        const aborted = controller.signal.aborted          // the user pressed Stop
        if (!aborted) setRequestError('The response could not be completed.')
        if (!receivedAny) {
          // Nothing came back: undo the optimistic bubbles and hand the typed text back, so a failed send never loses it.
          setMessages(prev => prev.slice(0, baseCount))
          setInput(current => (current.trim() ? current : text))
          if (!aborted) setFailedText(text)
        }
      }
    } finally {
      if (isCurrent()) setStreaming(false)
      if (streamAbort.current === controller) streamAbort.current = null
    }
  }, [input, streaming, userToken, messages, contextReady, refreshContext, handleTimerFromResponse, handleMapFromResponse, threadId, refreshConversations])

  const stopStreaming = () => { streamAbort.current?.abort() }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      sendMessage()
    }
  }

  const weather = worldState?.environment?.weather
  const location = worldState?.location
  const temporal = worldState?.temporal
  const renderedOwner = accountScope.current.snapshot()

  return (
    <div className="flex flex-col bg-jarvis-bg text-jarvis-text overflow-hidden" style={{ position: 'fixed', top: 0, left: 0, right: 0, bottom: 0 }}>

      {/* Header */}
      <header className="flex items-center justify-between px-2 py-1 border-b border-jarvis-border bg-jarvis-surface shrink-0">
        <div className="flex items-center gap-2">
          <button
            onClick={() => setSidebarOpen(!sidebarOpen)}
            className="flex h-11 min-w-[44px] items-center justify-center rounded bg-jarvis-border hover:bg-jarvis-accent/20 transition-colors text-jarvis-muted"
            aria-label="Conversations and settings"
            title="Conversations and settings"
          >
            <MessageSquare size={18} />
          </button>
          <span className="text-base font-semibold tracking-tight">JARVIS</span>
        </div>
        <div className="flex items-center gap-1.5 text-xs text-jarvis-muted">
          <button
            onClick={startNewConversation}
            className="flex h-11 min-w-[44px] items-center justify-center gap-1 rounded px-3 bg-jarvis-border hover:bg-jarvis-accent/20 transition-colors"
            title="New chat"
          >
            <Plus size={14} /> New
          </button>
          <button
            onClick={syncLocation}
            disabled={syncStatus === 'working'}
            className="flex h-11 min-w-[44px] items-center justify-center rounded px-3 bg-blue-900/40 hover:bg-blue-800/60 text-blue-300 transition-colors disabled:opacity-60"
            aria-label="Update my location"
            title="Update my location"
          >
            <span aria-live="polite">
              {syncStatus === 'working' ? 'Locating…' : syncStatus === 'done' ? 'Updated ✓' : syncStatus === 'failed' ? 'Failed' : '⌖ Locate'}
            </span>
          </button>
          <button
            onClick={() => setPanelOpen(!panelOpen)}
            className="relative flex h-11 min-w-[44px] items-center justify-center rounded bg-jarvis-border hover:bg-jarvis-accent/20 transition-colors"
            aria-label={nudges.length > 0 ? `Nudges (${nudges.length})` : 'Nudges'}
            title="Nudges"
          >
            <Bell size={18} />
            {nudges.length > 0 && (
              <span aria-hidden="true" className="absolute right-0.5 top-0.5 bg-red-500 text-white text-xs rounded-full w-4 h-4 flex items-center justify-center leading-none">
                {nudges.length}
              </span>
            )}
          </button>
        </div>
      </header>

      {!online && (
        <p role="status" className="px-3 py-2 text-sm text-yellow-300 bg-yellow-900/30 border-b border-yellow-700/30 shrink-0">
          You're offline. Messages will not send until you reconnect.
        </p>
      )}

      {requestError && (
        <div className="flex items-center gap-3 px-3 py-1 text-sm text-red-300 shrink-0">
          <p role="alert" className="flex-1">{requestError}</p>
          {failedText && (
            <button
              onClick={() => { const t = failedText; setFailedText(null); setRequestError(null); void sendMessage(t) }}
              className="min-h-[44px] rounded px-3 underline hover:text-white"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {/* Location denied banner */}
      {locationPermission === 'denied' && (
        <div className="bg-yellow-900/30 border-b border-yellow-700/30 px-4 py-2 text-xs text-yellow-400 flex items-center justify-between shrink-0">
          <span>📍 Location access is off, so weather and nearby results may be inaccurate. Enable it in your browser settings.</span>
        </div>
      )}

      {/* Rich context bar */}
      {worldState && (() => {
        const wb = worldState.environment?.weather
        const tmp = worldState.temporal
        const loc = worldState.location

        const getWeatherIcon = () => {
          const cond = wb?.condition || ''
          const isDay = wb?.is_day ?? true
          const precip = wb?.precipitation_mm || 0
          if (precip > 0.1 || cond.includes('rain') || cond.includes('drizzle')) return '🌧'
          if (cond.includes('thunder')) return '⛈'
          if (cond.includes('snow')) return '❄'
          if (cond.includes('fog') || cond.includes('mist')) return '🌫'
          if (cond.includes('partly_cloudy') || (cond.includes('cloud') && cond.includes('partly'))) return isDay ? '⛅' : '🌙'
          if (cond.includes('cloud') || cond.includes('overcast')) return '☁'
          if (!isDay) return '🌙'
          if (cond.includes('clear') || cond.includes('sunny')) return '☀'
          return isDay ? '🌤' : '🌙'
        }

        const rain1h = wb?.forecast_1h_rain_prob || 0
        const isRaining = (wb?.precipitation_mm || 0) > 0.1
        const district = loc?.district
        const city = loc?.city
        const locationStr = district && district !== city
          ? `${district}, ${city}`
          : city || 'Locating...'

        return (
          <div className="flex items-center gap-0 text-xs overflow-x-auto whitespace-nowrap border-b border-white/5 bg-gray-950/80 backdrop-blur-sm shrink-0">
            <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
              <span className="text-blue-400">📍</span>
              <span className="text-gray-300">{locationStr}</span>
            </div>
            <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
              <span>{getWeatherIcon()}</span>
              <span className="text-gray-300">{wb?.temp_c}°C</span>
            </div>
            {!isRaining && rain1h > 0.4 && (
              <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
                <span>🌧</span>
                <span className="text-blue-400">{Math.round(rain1h * 100)}% soon</span>
              </div>
            )}
            {isRaining && (
              <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
                <span>🌧</span>
                <span className="text-blue-400">Raining now</span>
              </div>
            )}
            {(wb?.uv_index ?? 0) >= 6 && wb?.is_day && (
              <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
                <span>🕶</span>
                <span className="text-yellow-400">UV {wb.uv_index}</span>
              </div>
            )}
            {(wb?.humidity_pct ?? 0) >= 75 && (
              <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
                <span>💧</span>
                <span className="text-gray-400">{wb?.humidity_pct}%</span>
              </div>
            )}
            {(wb?.wind_speed_kmh ?? 0) >= 20 && (
              <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
                <span>💨</span>
                <span className="text-gray-400">{wb?.wind_speed_kmh} km/h</span>
              </div>
            )}
            {wb?.tomorrow_max_c && (
              <div className="flex items-center gap-1 px-3 py-2 border-r border-white/5">
                <span>🌤</span>
                <span className="text-gray-400">Tomorrow {wb.tomorrow_max_c}°C</span>
              </div>
            )}
            {currentTime && (
              <div className="flex items-center gap-1 px-3 py-2 ml-auto">
                <span className="text-gray-400 text-xs">{currentTime}</span>
              </div>
            )}
          </div>
        )
      })()}

      {/* Chat or Voice */}
      <div className="flex-1 overflow-hidden flex flex-col min-h-0">
        {voiceActive && userToken ? (
          <div className="flex flex-col items-center justify-center h-full gap-6 px-4">
            <p className="text-jarvis-muted text-sm">Voice mode active</p>
            <div className="w-full max-w-lg flex-1 min-h-0 overflow-y-auto space-y-2" aria-live="polite">
              {messages.slice(-8).map((msg, i) => (
                <p key={`${messages.length - 8 + i}-${msg.role}`} className={`text-sm ${msg.role === 'user' ? 'text-right text-jarvis-text' : 'text-left text-jarvis-muted'}`}>
                  {msg.content}
                </p>
              ))}
              {partialVoiceTranscript && (
                <p className="text-right text-sm text-jarvis-muted/70 italic">{partialVoiceTranscript}</p>
              )}
            </div>
            <VoiceMode
              key={`${accountId}:${threadId}`}
              conversationId={threadId}
              onTranscript={(text, role, final) => {
                if (!accountScope.current.isCurrent(renderedOwner) || threadRef.current !== threadId) return
                if (!final) {
                  setPartialVoiceTranscript(text)
                  return
                }
                setPartialVoiceTranscript('')
                setMessages(prev => [...prev, { role, content: text }])
              }}
            />
            <button
              onClick={() => { setVoiceActive(false); window.speechSynthesis?.cancel() }}
              className="text-xs text-jarvis-muted hover:text-jarvis-text transition-colors"
            >
              Switch to text
            </button>
          </div>
        ) : (
          <>
            {/* Messages */}
            <div className="flex-1 overflow-y-auto px-3 py-4">
              <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col space-y-3">
              {messages.length === 0 && (
                <div className="flex flex-1 flex-col items-center justify-center text-center gap-3 px-4">
                  <p className="text-xl font-semibold text-jarvis-text">Good {getTimeOfDay(userTz)}, {userName || 'there'}.</p>
                  <p className="text-jarvis-muted text-sm">What's on your mind?</p>
                </div>
              )}
              {messages.map((msg, i) => {
                const displayContent = msg.content
                  .replace(/\s*__TIMER__:\d+(?:\.\d+)?:[^\n]+/gm, '')
                  .replace(/\s*__MAP_PLACES__:\[[\s\S]+?\](?:\n|$)/gm, '')
                  .replace(/\s*__MAP_ROUTE__:\{[\s\S]+?\}(?:\n|$)/gm, '')
                  .replace(/\*\*(.*?)\*\*/g, '$1')
                  .replace(/\*(.*?)\*/g, '$1')
                  .replace(/#{1,6}\s+/g, '')
                  .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
                  .trim()
                return (
                  <div key={i} className={`flex flex-col ${msg.role === 'user' ? 'items-end' : 'items-start'}`}>
                    <div className={`max-w-[85%] rounded-2xl px-3 py-2 text-sm leading-relaxed whitespace-pre-wrap break-words ${
                      msg.role === 'user'
                        ? 'bg-jarvis-accent text-white rounded-br-sm'
                        : 'bg-jarvis-surface text-jarvis-text rounded-bl-sm border border-jarvis-border'
                    }`}>
                      {displayContent || (streaming && i === messages.length - 1 ? '▋' : '')}
                    </div>
                    {READ_ALOUD && msg.role === 'assistant' && displayContent && !(streaming && i === messages.length - 1) && (
                      <ReadAloudButton text={msg.content} getToken={getToken} onError={setRequestError} />
                    )}
                    {activeTimer && activeTimer.msgIndex === i && (
                      <InlineTimer
                        key={`timer-${activeTimer.msgIndex}`}
                        label={activeTimer.label}
                        seconds={activeTimer.seconds}
                      />
                    )}
                    {activeMap && activeMap.msgIndex === i && (
                      <MapWidget
                        key={`map-${activeMap.msgIndex}`}
                        places={activeMap.places}
                        route={activeMap.route}
                        userLat={activeMap.userLat}
                        userLng={activeMap.userLng}
                        title={activeMap.title}
                      />
                    )}
                  </div>
                )
              })}
              <div ref={messagesEndRef} />
              </div>
            </div>

            {/* Input */}
            <div className="shrink-0 px-3 pt-2 pb-[max(8px,env(safe-area-inset-bottom))] border-t border-jarvis-border bg-jarvis-surface">
              <div className="mx-auto flex w-full max-w-3xl items-end gap-1.5">
                <textarea
                  value={input}
                  onChange={e => setInput(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder="Message JARVIS..."
                  rows={1}
                  aria-label="Message JARVIS"
                  className="flex-1 min-w-0 min-h-[44px] resize-none bg-jarvis-bg border border-jarvis-border rounded-xl px-3 py-2.5 text-sm text-jarvis-text placeholder:text-jarvis-muted focus:outline-none focus:border-jarvis-accent transition-colors"
                  style={{ maxHeight: '100px' }}
                />
                {userToken && DICTATION && (
                  <>
                    <DictationButton
                      getToken={getToken}
                      disabled={!threadId}
                      onError={setRequestError}
                      onText={text => {
                        setRequestError(null)
                        // Review first by default; "send immediately" sends it, unless a reply is still streaming.
                        if (sendDictated && !streaming) void sendMessage(text)
                        else setInput(prev => (prev.trim() ? `${prev.trimEnd()} ${text}` : text))
                      }}
                    />
                    <button
                      onClick={() => setVoiceActive(true)}
                      className="flex h-11 min-w-[44px] items-center justify-center gap-1.5 rounded-xl px-3 bg-jarvis-border hover:bg-jarvis-accent/20 transition-colors text-jarvis-muted hover:text-jarvis-accent shrink-0"
                      aria-label="Open live voice conversation"
                      title="Open live voice conversation"
                    >
                      <Radio size={16} />
                      <span className="text-xs">Live</span>
                    </button>
                  </>
                )}
                {userToken && !DICTATION && (
                  <button
                    onClick={() => setVoiceActive(true)}
                    className="flex h-11 min-w-[44px] items-center justify-center rounded-xl bg-jarvis-border hover:bg-jarvis-accent/20 transition-colors text-jarvis-muted hover:text-jarvis-accent shrink-0"
                    aria-label="Voice mode"
                    title="Voice mode"
                  >
                    <Mic size={18} />
                  </button>
                )}
                <button
                  onClick={() => (streaming ? stopStreaming() : void sendMessage())}
                  disabled={!streaming && (!input.trim() || !userToken || !threadId)}
                  aria-label={streaming ? 'Stop generating' : 'Send message'}
                  title={streaming ? 'Stop generating' : 'Send message'}
                  className="flex h-11 min-w-[44px] items-center justify-center rounded-xl bg-jarvis-accent hover:bg-jarvis-accent/80 disabled:opacity-40 disabled:cursor-not-allowed transition-colors text-white shrink-0"
                >
                  {streaming ? <Square size={16} /> : <Send size={18} />}
                </button>
              </div>
              {authChecked && !userToken && (
                <p className="text-xs text-jarvis-muted mt-1 text-center">
                  <a href="/login" className="text-jarvis-accent hover:underline">Sign in</a> to chat
                </p>
              )}
            </div>
          </>
        )}
      </div>

      {/* Conversation sidebar — minimal: titles + timestamps, clickable */}
      {sidebarOpen && userToken && (
        <div className="fixed inset-0 z-50 md:relative md:inset-auto md:w-72">
          <div className="absolute inset-0 bg-black/60 md:hidden" onClick={() => setSidebarOpen(false)} />
          <div className="absolute left-0 top-0 bottom-0 w-72 md:relative md:w-full bg-jarvis-surface border-r border-jarvis-border flex flex-col">
            <div className="flex items-center justify-between px-3 py-2 border-b border-jarvis-border shrink-0">
              <span className="text-sm font-medium">Conversations</span>
              <button onClick={() => setSidebarOpen(false)} className="min-h-[44px] min-w-[44px] text-jarvis-muted text-sm md:hidden">Close</button>
            </div>
            <div className="flex-1 overflow-y-auto">
              {conversations.length === 0 && (
                <p className="text-xs text-jarvis-muted px-3 py-4">No conversations yet.</p>
              )}
              {conversations.map(c => (
                <button
                  key={c.id}
                  onClick={() => switchConversation(c.id)}
                  className={`w-full min-h-[44px] text-left px-3 py-2 border-b border-jarvis-border/50 hover:bg-jarvis-accent/10 transition-colors ${
                    c.id === threadId ? 'bg-jarvis-accent/15' : ''
                  }`}
                >
                  <div className="text-sm truncate">{c.title || 'New conversation'}</div>
                  <div className="text-xs text-jarvis-muted">
                    {new Date(c.last_message_at).toLocaleString()}
                  </div>
                </button>
              ))}
            </div>
            {DICTATION && (
              <div className="shrink-0 border-t border-jarvis-border px-3 py-1">
                <label className="flex min-h-[44px] cursor-pointer select-none items-center gap-3 text-sm text-jarvis-text">
                  <input type="checkbox" className="h-5 w-5" checked={sendDictated} onChange={e => toggleSendDictated(e.target.checked)} />
                  Send dictated messages immediately
                </label>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Nudge panel */}
      {panelOpen && userToken && (
        <div className="fixed inset-0 z-50 md:relative md:inset-auto md:w-80">
          <div className="absolute inset-0 bg-black/60 md:hidden" onClick={() => setPanelOpen(false)} />
          <div className="absolute right-0 top-0 bottom-0 w-80 md:relative md:w-full">
            <NudgePanel
              token={userToken}
              onClose={() => setPanelOpen(false)}
              onPersonClick={(personId) => { window.location.href = `/people/${personId}` }}
            />
          </div>
        </div>
      )}
    </div>
  )
}

function getTimeOfDay(timeZone: string) {
  const lagosHour = new Date().toLocaleString('en-US', {
    timeZone,
    hour: 'numeric',
    hour12: false,
  })
  // Some Intl implementations represent midnight as 24 with hour12: false.
  const hour = parseInt(lagosHour, 10) % 24
  if (hour >= 5 && hour < 12) return 'morning'
  if (hour >= 12 && hour < 17) return 'afternoon'
  if (hour >= 17 && hour < 21) return 'evening'
  return 'night'
}

function InlineTimer({ label, seconds }: { label: string; seconds: number }) {
  const [remaining, setRemaining] = useState(seconds)
  const [done, setDone] = useState(false)
  const doneRef = useRef(false)

  // Countdown tick — only touches state, no browser APIs
  useEffect(() => {
    if (doneRef.current) return
    const interval = setInterval(() => {
      setRemaining(prev => {
        if (prev <= 1) {
          clearInterval(interval)
          if (!doneRef.current) {
            doneRef.current = true
            setDone(true)
          }
          return 0
        }
        return prev - 1
      })
    }, 1000)
    return () => clearInterval(interval)
  }, [label, seconds])

  // Fire audio/speech/notification after done state is committed
  useEffect(() => {
    if (!done) return
    // Chime
    try {
      const AC = window.AudioContext || (window as any).webkitAudioContext
      if (AC) {
        const ctx = new AC()
        ;[523.25, 659.25, 783.99].forEach((freq, i) => {
          const osc = ctx.createOscillator()
          const gain = ctx.createGain()
          osc.connect(gain)
          gain.connect(ctx.destination)
          osc.frequency.value = freq
          osc.type = 'sine'
          const t = ctx.currentTime + i * 0.4
          gain.gain.setValueAtTime(0, t)
          gain.gain.linearRampToValueAtTime(0.3, t + 0.05)
          gain.gain.linearRampToValueAtTime(0, t + 0.8)
          osc.start(t)
          osc.stop(t + 0.8)
        })
        setTimeout(() => ctx.close(), 3000)
      }
    } catch {}
    // Speech
    try {
      window.speechSynthesis?.cancel()
      window.speechSynthesis?.speak(new SpeechSynthesisUtterance(`Timer done: ${label}`))
    } catch {}
    // Notification
    try {
      if (Notification.permission === 'granted') {
        new Notification('⏰ JARVIS', { body: `${label} — done!` })
      }
    } catch {}
  }, [done, label])

  const mins = Math.floor(remaining / 60)
  const secs = remaining % 60
  const display = mins > 0
    ? `${mins}:${String(secs).padStart(2, '0')}`
    : `${String(secs).padStart(2, '0')}`

  if (done) {
    return (
      <div className="mt-2 flex items-center gap-2 text-green-400 text-sm font-medium">
        <span>⏰</span>
        <span>{label} — Done!</span>
        <span>🔔</span>
      </div>
    )
  }

  return (
    <div className="mt-2 inline-flex items-center gap-3 bg-gray-800/80 border border-white/10 rounded-xl px-4 py-2">
      <span className="text-blue-400">⏰</span>
      <span className="text-gray-300 text-sm">{label}</span>
      <span className="font-mono font-bold text-white text-lg tabular-nums">{display}</span>
    </div>
  )
}

