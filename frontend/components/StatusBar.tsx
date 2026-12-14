'use client'

import { useEffect, useRef, useState } from 'react'
import { Bell, Cloud, CloudFog, CloudLightning, CloudMoon, CloudRain, CloudSnow, CloudSun, Droplets, MapPin, Moon, Sun, Timer, Wind, X } from 'lucide-react'
import type { WorldState } from '@/types'
import { fixIsApproximate, fullLocation, rainLabel, shortLocation, weatherIsCurrent, weatherKind, type NextDue, type WeatherKind } from '@/lib/home-ui'

interface Props {
  worldState: WorldState
  now: number                  // ms; ticks once a second in the page
  due: NextDue | null          // the soonest timer or reminder, shown only when one exists (the phone already shows the clock)
  syncStatus: 'idle' | 'working' | 'done' | 'failed'
  onSync: () => void
}

const ICONS: Record<WeatherKind, typeof Sun> = {
  storm: CloudLightning, rain: CloudRain, snow: CloudSnow, fog: CloudFog,
  'partly-day': CloudSun, 'partly-night': CloudMoon, cloud: Cloud, night: Moon, sun: Sun,
}

// One row that never scrolls sideways: a short place name, the weather and the temperature, and the time until the next timer or reminder (nothing when there is none). The detail
// (full place, rain chance, UV, humidity, wind, tomorrow, Update my location) is behind a tap, in a sheet.
export function StatusBar({ worldState, now, due, syncStatus, onSync }: Props) {
  const [open, setOpen] = useState(false)
  const opener = useRef<HTMLButtonElement>(null)
  const weather = worldState.environment?.weather
  const loc = worldState.location
  const approx = fixIsApproximate(worldState._meta)    // a fix worse than 500 m (or a default place): city only, marked approximate
  const Icon = ICONS[weatherKind(weather?.condition, weather?.is_day, weather?.precipitation_mm)]
  const temp = typeof weather?.temp_c === 'number' ? `${Math.round(weather.temp_c)}°C` : ''
  const rain1h = weather?.forecast_1h_rain_prob || 0
  const current = weatherIsCurrent(weather, worldState._meta, now)       // fresh data for a recent real fix
  const rain = rainLabel(weather, worldState._meta, now)

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { setOpen(false); opener.current?.focus() } }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  const syncLabel = syncStatus === 'working' ? 'Locating…' : syncStatus === 'done' ? 'Updated' : syncStatus === 'failed' ? 'Failed' : 'Update my location'

  return (
    <>
      <button
        ref={opener}
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
        aria-label="Location and conditions"
        className="flex h-11 w-full shrink-0 items-center gap-3 border-b border-jarvis-border bg-jarvis-surface px-3 text-xs text-jarvis-text pl-[max(12px,env(safe-area-inset-left))] pr-[max(12px,env(safe-area-inset-right))]"
      >
        <span className="flex min-w-0 items-center gap-2">
          <MapPin size={14} className="shrink-0 text-jarvis-link" aria-hidden="true" />
          <span className="truncate" title={approx ? 'Approximate location' : undefined}>{shortLocation(loc, approx)}</span>
        </span>
        {temp && (
          <span className={`flex shrink-0 items-center gap-2 ${current ? '' : 'opacity-60'}`} title={current ? undefined : 'Last known weather: your location or the data is not current'}>
            <Icon size={14} className="text-jarvis-muted" aria-hidden="true" />
            <span>{temp}</span>
            {!current && <span className="text-xs text-jarvis-muted">not live</span>}
          </span>
        )}
        {rain && <span className="min-w-0 truncate text-jarvis-link">{rain}</span>}
        {due && (
          <span className="ml-auto flex min-w-0 shrink items-center gap-1 text-jarvis-text" aria-label={`Next ${due.kind}: ${due.title} in ${due.until}`}>
            {due.kind === 'timer' ? <Timer size={13} className="shrink-0 text-jarvis-warning" aria-hidden="true" /> : <Bell size={13} className="shrink-0 text-jarvis-warning" aria-hidden="true" />}
            <span className="truncate">{due.title}</span>
            <span className="shrink-0 tabular-nums text-jarvis-muted">{due.until}</span>
          </span>
        )}
      </button>

      {open && (
        <div className="fixed inset-0 z-50 flex items-end justify-center md:items-center" role="presentation">
          <div className="absolute inset-0 bg-jarvis-scrim" onClick={() => { setOpen(false); opener.current?.focus() }} />
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Location and conditions"
            className="relative w-full max-w-md rounded-t-2xl border border-jarvis-border bg-jarvis-surface p-4 pb-[max(16px,env(safe-area-inset-bottom))] md:rounded-2xl"
          >
            <div className="mb-3 flex items-center justify-between">
              <p className="flex items-center gap-2 text-sm font-medium"><MapPin size={16} className="text-jarvis-link" aria-hidden="true" />{fullLocation(loc, approx)}</p>
              <button onClick={() => { setOpen(false); opener.current?.focus() }} className="flex h-11 min-w-[44px] items-center justify-center rounded-lg text-jarvis-muted hover:text-jarvis-text" aria-label="Close">
                <X size={18} />
              </button>
            </div>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
              {weather?.description || weather?.condition ? <Row label="Now" value={`${temp ? temp + ', ' : ''}${(weather?.description || weather?.condition || '').replace(/_/g, ' ')}`} /> : null}
              {rain1h > 0 && <Row label="Rain chance, next hour (forecast)" value={`${Math.round(rain1h * 100)}%`} />}
              {(weather?.uv_index ?? 0) > 0 && <Row label="UV index" value={String(weather?.uv_index)} />}
              {typeof weather?.humidity_pct === 'number' && <Row label="Humidity" value={`${weather.humidity_pct}%`} icon={<Droplets size={14} aria-hidden="true" />} />}
              {typeof weather?.wind_speed_kmh === 'number' && <Row label="Wind" value={`${weather.wind_speed_kmh} km/h`} icon={<Wind size={14} aria-hidden="true" />} />}
              {weather?.tomorrow_max_c ? <Row label="Tomorrow" value={`up to ${weather.tomorrow_max_c}°C`} /> : null}
            </dl>
            <button
              onClick={onSync}
              disabled={syncStatus === 'working'}
              className="mt-4 flex h-11 w-full items-center justify-center rounded-xl bg-jarvis-accent/40 px-3 text-sm text-jarvis-link transition-colors hover:bg-jarvis-accent/60 disabled:opacity-60"
              aria-label="Update my location"
            >
              <span aria-live="polite">{syncLabel}</span>
            </button>
          </div>
        </div>
      )}
    </>
  )
}

function Row({ label, value, icon }: { label: string; value: string; icon?: React.ReactNode }) {
  return (
    <>
      <dt className="flex items-center gap-2 text-jarvis-muted">{icon}{label}</dt>
      <dd className="text-right text-jarvis-text">{value}</dd>
    </>
  )
}
