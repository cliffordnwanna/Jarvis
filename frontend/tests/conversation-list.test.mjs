import test from 'node:test'
import assert from 'node:assert/strict'
import { groupConversations, shortWhen, filterConversations } from '../lib/conversation-list.ts'

// Monday 14 Dec 2026, 10:30 in Lagos (09:30 UTC)
const NOW = Date.parse('2026-12-14T09:30:00Z')
const TZ = 'Africa/Lagos'
const at = (iso, id = iso, title = id) => ({ id, title, created_at: iso, last_message_at: iso })

test('conversations are grouped Today / Yesterday / Previous 7 days / Earlier in the owner\'s time zone, newest first', () => {
  const list = [
    at('2026-12-01T10:00:00Z', 'old'),
    at('2026-12-14T08:00:00Z', 'this-morning'),
    at('2026-12-13T22:30:00Z', 'late-last-night'),     // 23:30 Lagos on the 13th: yesterday, though only 11 hours ago
    at('2026-12-13T23:30:00Z', 'just-after-midnight'), // 00:30 Lagos on the 14th: today
    at('2026-12-10T12:00:00Z', 'thursday'),
  ]
  const groups = groupConversations(list, NOW, TZ)
  assert.deepEqual(groups.map(g => [g.label, g.items.map(c => c.id)]), [
    ['Today', ['this-morning', 'just-after-midnight']],
    ['Yesterday', ['late-last-night']],
    ['Previous 7 days', ['thursday']],
    ['Earlier', ['old']],
  ])
})

test('empty groups are left out, and a bad date sorts last without crashing', () => {
  const groups = groupConversations([at('2026-12-14T08:00:00Z', 'a'), { id: 'b', title: 'b', created_at: 'nope', last_message_at: 'nope' }], NOW, TZ)
  assert.deepEqual(groups.map(g => g.label), ['Today', 'Earlier'])
  assert.deepEqual(groupConversations([], NOW, TZ), [])
})

test('short times: a clock today, Yesterday, a weekday this week, then a date', () => {
  assert.equal(shortWhen('2026-12-14T08:05:00Z', NOW, TZ), '09:05')
  assert.equal(shortWhen('2026-12-13T12:00:00Z', NOW, TZ), 'Yesterday')
  assert.equal(shortWhen('2026-12-10T12:00:00Z', NOW, TZ), 'Thu')
  assert.equal(shortWhen('2026-11-30T12:00:00Z', NOW, TZ), '30 Nov')
  assert.equal(shortWhen('2025-11-30T12:00:00Z', NOW, TZ), '30 Nov 2025')
  assert.equal(shortWhen('nope', NOW, TZ), '')
})

test('search matches titles case-insensitively, untitled chats as "New conversation"', () => {
  const list = [at('2026-12-14T08:00:00Z', '1', 'Week planning'), at('2026-12-14T08:00:00Z', '2', 'Telegram · Mon 14 Dec'), { ...at('2026-12-14T08:00:00Z', '3'), title: null }]
  assert.deepEqual(filterConversations(list, 'TELEGRAM').map(c => c.id), ['2'])
  assert.deepEqual(filterConversations(list, '  ').map(c => c.id), ['1', '2', '3'])
  assert.deepEqual(filterConversations(list, 'new conv').map(c => c.id), ['3'])
})
