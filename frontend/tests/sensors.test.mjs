import test from 'node:test'
import assert from 'node:assert/strict'
import { collectSensors, rememberGps } from '../lib/sensors.ts'

function stub({ position, error }) {
  const store = new Map()
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) },
  })
  Object.defineProperty(globalThis, 'document', { configurable: true, value: { hidden: false } })
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      platform: 'iPhone',
      geolocation: {
        getCurrentPosition: (ok, fail) => (position ? ok(position) : fail({ message: error || 'denied' })),
      },
    },
  })
  return store
}

test('a live GPS read is sent with the time the browser took it and source gps', async () => {
  const store = stub({ position: { coords: { latitude: 6.45, longitude: 3.38 }, timestamp: 1_700_000_000_000 } })
  const s = await collectSensors()
  assert.equal(s.fix_source, 'gps')
  assert.equal(s.fix_time_ms, 1_700_000_000_000)
  assert.deepEqual(JSON.parse(store.get('jarvis_last_gps')), { lat: 6.45, lng: 3.38, t: 1_700_000_000_000 })
})

test('a failed read replays the stored fix and says so, with the age of the ORIGINAL fix', async () => {
  const store = stub({ error: 'timeout' })
  rememberGps(6.45, 3.38, 1_699_990_000_000)
  const s = await collectSensors()
  assert.equal(s.fix_source, 'cached')
  assert.equal(s.fix_time_ms, 1_699_990_000_000)          // not "now": the server can then call it stale
  assert.equal(s.lat, 6.45)
  assert.ok(store.get('jarvis_last_gps'))
})

test('a cache saved before the timestamp existed is sent as cached with no time (age unknown)', async () => {
  const store = stub({ error: 'timeout' })
  store.set('jarvis_last_gps', JSON.stringify({ lat: 6.45, lng: 3.38 }))
  const s = await collectSensors()
  assert.equal(s.fix_source, 'cached')
  assert.equal('fix_time_ms' in s, false)
})

test('no fix and no cache falls back to the default and is labelled as such', async () => {
  stub({ error: 'denied' })
  const s = await collectSensors()
  assert.equal(s.fix_source, 'default')
  assert.equal(s.location_accurate, false)
})
