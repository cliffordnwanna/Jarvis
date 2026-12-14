import test from 'node:test'
import assert from 'node:assert/strict'
import { parseCard, eventTime, senderName } from '../lib/genui-schema.ts'

const calendar = { type: 'calendar_day', version: 1, props: { range: 'today', day: '2026-12-14', events: [
  { title: 'Design review', start: '2026-12-14T10:00:00+01:00', end: '2026-12-14T11:00:00+01:00', all_day: false, location: 'Lekki' },
  { title: 'Holiday', start: '2026-12-14', end: '2026-12-15', all_day: true, location: null }] } }

test('a valid card parses; the three kinds', () => {
  assert.equal(parseCard(calendar).type, 'calendar_day')
  assert.equal(parseCard({ type: 'email_list', version: 1, props: { messages: [{ from: 'Bank <b@x.com>', subject: 'Hi', date: 'Mon', ms: 1 }] } }).type, 'email_list')
  assert.equal(parseCard({ type: 'weather', version: 1, props: { place: 'Lagos', temp_c: 31, condition: 'Clouds', rain_chance: 0.7, raining_now: false } }).type, 'weather')
})

test('anything unknown or malformed is dropped (the text answer still shows)', () => {
  for (const bad of [null, 'x', {}, { type: 'script', version: 1, props: {} }, { ...calendar, version: 2 },
    { type: 'calendar_day', version: 1, props: { events: 'nope' } }, { type: 'weather', version: 1, props: { temp_c: 'hot' } },
    { type: 'email_list', version: 1, props: { messages: [{ from: 1 }] } }, { type: 'weather', version: 1, props: { place: 'x', temp_c: 1, condition: '', rain_chance: 7, raining_now: false } }]) {
    assert.equal(parseCard(bad), null, JSON.stringify(bad))
  }
})

test('strings are capped even if the server sent more', () => {
  const long = { ...calendar, props: { ...calendar.props, events: [{ ...calendar.props.events[0], title: 'x'.repeat(5000) }] } }
  assert.equal(parseCard(long), null)
})

test('event times read straight from the owner-local timestamp; senders lose their address', () => {
  assert.equal(eventTime(calendar.props.events[0]), '10:00 – 11:00')
  assert.equal(eventTime(calendar.props.events[1]), 'All day')
  assert.equal(eventTime({ title: 't', start: '2026-12-14T09:30:00+01:00', end: null, all_day: false, location: null }), '09:30')
  assert.equal(senderName('Bank of X <alerts@bank.example>'), 'Bank of X')
  assert.equal(senderName('"Ada O." <ada@example.invalid>'), 'Ada O.')
  assert.equal(senderName('plain@example.invalid'), 'plain@example.invalid')
})
