import test from 'node:test'
import assert from 'node:assert/strict'
import { weatherKind, badgeLabel, shortLocation, fullLocation, fixIsApproximate, composerAction, viewportBox } from '../lib/home-ui.ts'

test('weather icon names follow the same rules as before', () => {
  assert.equal(weatherKind('thunderstorm', true, 0), 'storm')
  assert.equal(weatherKind('Clouds', true, 0), 'cloud')
  assert.equal(weatherKind('clear', true, 0), 'sun')
  assert.equal(weatherKind('clear', false, 0), 'night')
  assert.equal(weatherKind('partly_cloudy', false, 0), 'partly-night')
  assert.equal(weatherKind('partly_cloudy', true, 0), 'partly-day')
  assert.equal(weatherKind('overcast', true, 0.5), 'cloud')         // precipitation alone no longer wins: it is model output that lingers after rain stops (it drew rain under a dry sky)
  assert.equal(weatherKind(undefined, undefined, undefined), 'sun')
})

test('the bell badge is capped and hidden at zero', () => {
  assert.deepEqual([0, 1, 9, 10, 20].map(badgeLabel), ['', '1', '9', '9+', '9+'])
})

test('short and full location names', () => {
  assert.equal(shortLocation({ district: 'Ipaja', city: 'Lagos' }), 'Ipaja')
  assert.equal(shortLocation({ city: 'Lagos' }), 'Lagos')
  assert.equal(shortLocation(undefined), 'Locating…')
  assert.equal(fullLocation({ district: 'Ipaja', city: 'Lagos' }), 'Ipaja, Lagos')
  assert.equal(fullLocation({ district: 'Lagos', city: 'Lagos' }), 'Lagos')
  // an approximate fix never shows the neighbourhood
  assert.equal(shortLocation({ district: 'Ipaja', city: 'Lagos' }, true), '≈ Lagos')
  assert.equal(fullLocation({ district: 'Ipaja', city: 'Lagos' }, true), 'Lagos (approximate)')
  assert.equal(fixIsApproximate({ fix_source: 'gps', fix_accuracy_m: 4200 }), true)
  assert.equal(fixIsApproximate({ fix_source: 'gps', fix_accuracy_m: 18 }), false)
  assert.equal(fixIsApproximate({ fix_source: 'default' }), true)
  assert.equal(fixIsApproximate({ fix_source: 'gps' }), false)
})

test('the composer shows Stop while streaming, Send with text, Live when empty', () => {
  assert.equal(composerAction({ streaming: true, hasText: true, signedIn: true }), 'stop')
  assert.equal(composerAction({ streaming: false, hasText: true, signedIn: true }), 'send')
  assert.equal(composerAction({ streaming: false, hasText: false, signedIn: true }), 'live')
  assert.equal(composerAction({ streaming: false, hasText: true, signedIn: false }), 'send-disabled')
  assert.equal(composerAction({ streaming: false, hasText: false, signedIn: false }), 'send-disabled')
})

test('the app follows the visual viewport only while the keyboard shrinks it', () => {
  assert.equal(viewportBox({ height: 844, offsetTop: 0 }, 844), null)
  assert.deepEqual(viewportBox({ height: 510.4, offsetTop: 0 }, 844), { height: 510, top: 0 })
  assert.deepEqual(viewportBox({ height: 510, offsetTop: 120.6 }, 844), { height: 510, top: 121 })
  assert.equal(viewportBox(null, 844), null)
  assert.equal(viewportBox({ height: 0, offsetTop: 0 }, 844), null)
})

// ---- weather wording and the next timer or reminder (the status row) ----------------------------------------------------------------
import { formatUntil, nextDue, rainLabel, weatherIsCurrent, weatherKind as kindOf } from '../lib/home-ui.ts'

const NOW = Date.parse('2026-12-03T10:00:00Z')
const freshWeather = (extra = {}) => ({ fetched_at: new Date(NOW - 5 * 60_000).toISOString(), forecast_1h_rain_prob: 0.7, ...extra })
const goodFix = { fix_source: 'gps', fix_time_ms: NOW - 2 * 60_000 }

test('"Raining now" needs the observed condition: a forecast is worded as a forecast', () => {
  assert.equal(rainLabel(freshWeather({ raining_now: false }), goodFix, NOW), '70% chance of rain in the next hour')
  assert.equal(rainLabel(freshWeather({ raining_now: true }), goodFix, NOW), 'Raining now')
  assert.equal(rainLabel(freshWeather(), goodFix, NOW), '70% chance of rain in the next hour')     // an old cached state without raining_now never claims rain now
  assert.equal(rainLabel(freshWeather({ forecast_1h_rain_prob: 0.2 }), goodFix, NOW), '')
})

test('weather is not shown as current for a default place, an old fix or old data', () => {
  assert.equal(weatherIsCurrent(freshWeather(), goodFix, NOW), true)
  assert.equal(rainLabel(freshWeather({ raining_now: true }), { fix_source: 'default', fix_time_ms: NOW }, NOW), '')
  assert.equal(rainLabel(freshWeather({ raining_now: true }), { fix_source: 'gps', fix_time_ms: NOW - 40 * 60_000 }, NOW), '')
  assert.equal(rainLabel(freshWeather({ raining_now: true, fetched_at: new Date(NOW - 50 * 60_000).toISOString() }), goodFix, NOW), '')
  assert.equal(rainLabel(freshWeather({ raining_now: true }), { fix_source: 'gps' }, NOW), '')      // fix time unknown
  assert.equal(weatherIsCurrent(undefined, goodFix, NOW), false)
})

test('the rain icon follows the condition, not precipitation alone', () => {
  assert.equal(kindOf('clear', true, 0.8), 'sun')
  assert.equal(kindOf('light_rain', true, 0), 'rain')
  assert.equal(kindOf('thunderstorm', true, 0), 'storm')
})

test('formatUntil', () => {
  assert.equal(formatUntil(30_000), '30s')
  assert.equal(formatUntil(5 * 60_000), '5 min')
  assert.equal(formatUntil(135 * 60_000), '2h 15m')
  assert.equal(formatUntil(3 * 3600_000), '3h')
  assert.equal(formatUntil(50 * 3600_000), '2 d')
})

test('nextDue: nothing when there is nothing; otherwise the soonest of the timer and the reminders; past ones are ignored', () => {
  assert.equal(nextDue(null, [], NOW), null)
  assert.equal(nextDue({ label: 'pasta', endsAt: NOW - 1000 }, [{ title: 'old', scheduled_at: new Date(NOW - 5000).toISOString() }], NOW), null)
  const reminders = [{ title: 'Call the bank', scheduled_at: new Date(NOW + 135 * 60_000).toISOString() }, { title: 'Gym', scheduled_at: new Date(NOW + 600 * 60_000).toISOString() }]
  assert.deepEqual(nextDue(null, reminders, NOW), { kind: 'reminder', title: 'Call the bank', until: '2h 15m' })
  assert.deepEqual(nextDue({ label: 'pasta', endsAt: NOW + 4 * 60_000 }, reminders, NOW), { kind: 'timer', title: 'pasta', until: '4 min' })
})

test('nextDue ignores a malformed reminders payload', () => { assert.equal(nextDue(null, {}, NOW), null); assert.equal(nextDue(null, undefined, NOW), null) })
