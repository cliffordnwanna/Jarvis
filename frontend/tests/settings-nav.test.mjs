import test from 'node:test'
import assert from 'node:assert/strict'
import { resolveSettings, SECTIONS, SERVICES, backTarget } from '../lib/settings-nav.ts'

test('the five sections, in order', () => {
  assert.deepEqual(SECTIONS.map(s => [s.id, s.label]), [
    ['profile', 'Profile'], ['connections', 'Connections'], ['notifications', 'Notifications'], ['voice', 'Voice & dictation'], ['about', 'About'],
  ])
})

test('paths resolve to a section and, under Connections, a service', () => {
  assert.deepEqual(resolveSettings([]), { section: null, service: null })
  assert.deepEqual(resolveSettings(['notifications']), { section: 'notifications', service: null })
  assert.deepEqual(resolveSettings(['connections', 'google_gmail']), { section: 'connections', service: 'google_gmail' })
  assert.deepEqual(resolveSettings(['connections', 'portfolio']), { section: 'connections', service: 'portfolio' })
  assert.deepEqual(resolveSettings(['connections', 'notion']), { section: 'connections', service: 'notion' })
  assert.ok(SERVICES.includes('google_drive'))
})

test('unknown or malformed paths fall back to the list, never a blank screen', () => {
  for (const path of [['nope'], ['connections', 'nope'], ['profile', 'extra'], ['connections', 'google_gmail', 'more'], ['__proto__']]) {
    assert.deepEqual(resolveSettings(path), { section: null, service: null }, path.join('/'))
  }
})

test('back goes one level up: service -> Connections, section -> the list', () => {
  assert.deepEqual(backTarget({ section: 'connections', service: 'google_gmail' }), { href: '/settings/connections', label: 'Connections' })
  assert.deepEqual(backTarget({ section: 'about', service: null }), { href: '/settings', label: 'Settings' })
  assert.equal(backTarget({ section: null, service: null }), null)
})
