import test from 'node:test'
import assert from 'node:assert/strict'
import { locationLine, isApproximate, accuracyText } from '../lib/location-text.ts'

test('a precise fix shows the neighbourhood, how fresh it is and the accuracy', () => {
  assert.equal(locationLine({ area: 'Lekki', city: 'Lagos', country: 'Nigeria', source: 'gps', fixAgeMin: 0, accuracyM: 18 }),
    'Lekki, Lagos, Nigeria · updated just now · ±18 m')
})

test('worse than 500 m is approximate: no neighbourhood is shown, and it says so', () => {
  assert.equal(isApproximate(501, 'gps'), true)
  assert.equal(isApproximate(500, 'gps'), false)
  assert.equal(locationLine({ area: 'Marina', city: 'Lagos', country: 'Nigeria', source: 'gps', fixAgeMin: 3, accuracyM: 4200 }),
    'Lagos, Nigeria · updated 3 min ago · ±4.2 km · approximate')
})

test('a default place is never presented as a position; no accuracy is simply left out', () => {
  assert.equal(locationLine({ city: 'Lagos', country: 'Nigeria', source: 'default', fixAgeMin: null, accuracyM: null }),
    'Lagos, Nigeria · a default place, not your position')
  assert.equal(locationLine({ fixAgeMin: null, accuracyM: null }), 'No location yet')
  assert.equal(accuracyText(999), '±999 m')
})

test('an old fix is flagged', () => {
  assert.match(locationLine({ city: 'Lagos', source: 'gps', fixAgeMin: 40, accuracyM: 20 }), /may be out of date/)
})
