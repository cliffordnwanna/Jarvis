import test from 'node:test'
import assert from 'node:assert/strict'
import { toolLabel, usedLine } from '../lib/tool-labels.ts'

test('a running tool reads as what JARVIS is doing; a finished one as a short noun', () => {
  assert.deepEqual(toolLabel('calendar_list'), { doing: 'Checking your calendar', noun: 'Calendar' })
  assert.deepEqual(toolLabel('web_search'), { doing: 'Searching the web', noun: 'Web' })
  assert.deepEqual(toolLabel('gmail_read'), { doing: 'Reading your email', noun: 'Email' })
  assert.deepEqual(toolLabel('create_reminder'), { doing: 'Setting a reminder', noun: 'Reminder' })
})

test('an unknown tool still gets a sensible label, never the raw name', () => {
  assert.deepEqual(toolLabel('future_thing_tool'), { doing: 'Working on it', noun: 'Future thing' })
  assert.deepEqual(toolLabel(''), { doing: 'Working on it', noun: 'Tool' })
})

test('the "Used" line names each kind once, in order', () => {
  assert.equal(usedLine(['calendar_list', 'get_world_state', 'calendar_list', 'gmail_search', 'gmail_read']), 'Used Calendar · Weather & location · Email')
  assert.equal(usedLine([]), '')
})
