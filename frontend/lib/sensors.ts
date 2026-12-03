const LAST_GPS_KEY = 'jarvis_last_gps'

interface GpsResult {
  lat: number
  lng: number
  accurate: boolean
  error: string | null
  // When the fix was taken (epoch ms, if known) and where it came from: the server uses them to say how old the location is.
  fixTime: number | null
  source: 'gps' | 'cached' | 'default'
  accuracyM: number | null   // the browser's accuracy radius in metres, when it gave one
}

interface SensorPayload {
  lat?: number
  lng?: number
  timezone: string
  location_accurate?: boolean
  fix_time_ms?: number
  fix_source?: 'gps' | 'cached' | 'default'
  fix_accuracy_m?: number
  device: {
    network_type: string
    platform: string
    headphones_connected: boolean
    screen_on: boolean
  }
}

// Remember a fix WITH the time it was taken, so a later replay can say how old it is.
export function rememberGps(lat: number, lng: number, t: number = Date.now(), accuracyM?: number | null) {
  const acc = typeof accuracyM === 'number' && Number.isFinite(accuracyM) && accuracyM >= 0 ? accuracyM : undefined
  localStorage.setItem(LAST_GPS_KEY, JSON.stringify({ lat, lng, t, ...(acc !== undefined ? { acc } : {}) }))
}

function validAccuracy(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null
}

async function getGps(): Promise<GpsResult> {
  return new Promise((resolve) => {
    if (!navigator.geolocation) {
      resolve({ lat: 6.5244, lng: 3.3792, accurate: false, error: 'Geolocation not supported', fixTime: Date.now(), source: 'default', accuracyM: null })
      return
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        rememberGps(pos.coords.latitude, pos.coords.longitude, pos.timestamp, pos.coords.accuracy)
        resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude, accurate: true, error: null, fixTime: pos.timestamp, source: 'gps', accuracyM: validAccuracy(pos.coords.accuracy) })
      },
      (err) => {
        const cached = localStorage.getItem(LAST_GPS_KEY)
        if (cached) {
          try {
            const { lat, lng, t, acc } = JSON.parse(cached)
            // A replayed fix: older caches saved before this change have no time (null = "age unknown" on the server) and no accuracy.
            resolve({ lat, lng, accurate: true, error: `Using last known location: ${err.message}`, fixTime: typeof t === 'number' ? t : null, source: 'cached', accuracyM: validAccuracy(acc) })
            return
          } catch (_) {}
        }
        resolve({ lat: 6.5244, lng: 3.3792, accurate: false, error: err.message, fixTime: Date.now(), source: 'default', accuracyM: null })
      },
      { timeout: 8000, maximumAge: 300000, enableHighAccuracy: false }
    )
  })
}

export async function collectSensors(): Promise<SensorPayload> {
  const gps = await getGps()

  const connection = (navigator as any).connection || {}
  const platform = navigator.platform || 'web'

  return {
    lat: gps.lat,
    lng: gps.lng,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    location_accurate: gps.accurate,
    ...(gps.fixTime ? { fix_time_ms: Math.round(gps.fixTime) } : {}),
    fix_source: gps.source,
    ...(gps.accuracyM !== null ? { fix_accuracy_m: Math.round(gps.accuracyM) } : {}),
    device: {
      network_type: connection.type || 'unknown',
      platform:
        platform.toLowerCase().includes('mac') || platform.toLowerCase().includes('win')
          ? 'desktop'
          : 'mobile',
      headphones_connected: false,
      screen_on: !document.hidden,
    },
  }
}
