import test from 'node:test'
import assert from 'node:assert/strict'
import { weatherKind, badgeLabel, shortLocation, fullLocation, composerAction, viewportBox } from '../lib/home-ui.ts'

test('weather icon names follow the same rules as before', () => {
  assert.equal(weatherKind('thunderstorm', true, 0), 'storm')
  assert.equal(weatherKind('Clouds', true, 0), 'cloud')
  assert.equal(weatherKind('clear', true, 0), 'sun')
  assert.equal(weatherKind('clear', false, 0), 'night')
  assert.equal(weatherKind('partly_cloudy', false, 0), 'partly-night')
  assert.equal(weatherKind('partly_cloudy', true, 0), 'partly-day')
  assert.equal(weatherKind('overcast', true, 0.5), 'rain')          // measurable rain wins over the condition text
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
