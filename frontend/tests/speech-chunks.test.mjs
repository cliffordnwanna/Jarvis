import test from 'node:test'
import assert from 'node:assert/strict'
import { splitForSpeech } from '../lib/speech-chunks.ts'

test('a short reply is one piece', () => {
  assert.deepEqual(splitForSpeech('Your sister is Dalia.'), ['Your sister is Dalia.'])
})

test('the first piece is one short sentence so audio can start early; later pieces pack several sentences', () => {
  const text = 'It is sunny today and warm outside, which is great. ' + 'Tomorrow looks cooler. '.repeat(30)
  const chunks = splitForSpeech(text)
  assert.ok(chunks.length >= 3)
  assert.equal(chunks[0], 'It is sunny today and warm outside, which is great.')
  assert.ok(chunks.slice(1).every(c => c.length <= 380))
  assert.ok(chunks[1].split('Tomorrow').length > 5)           // packed, not one sentence per request
})

test('nothing is lost or reordered when pieces are joined back', () => {
  const text = 'One. Two! Three? Four five six. ' + 'Seven eight nine ten. '.repeat(40)
  const joined = splitForSpeech(text).join(' ').replace(/\s+/g, ' ').trim()
  assert.equal(joined, text.replace(/\s+/g, ' ').trim().slice(0, 3000).trim())
})

test('an over-long sentence is cut at a comma or space, never mid-word beyond the limit', () => {
  const sentence = ('alpha beta gamma delta, ').repeat(60)
  const chunks = splitForSpeech(sentence + '.')
  assert.ok(chunks.length > 2)
  assert.ok(chunks.every(c => c.length <= 380))
})

test('app sentinels are removed before splitting, even when their JSON holds sentence punctuation', () => {
  const text = 'Here are two places. __MAP_PLACES__:[{"name":"A. B. Cafe","lat":1.0,"lng":2.0}]\nEnjoy.'
  const joined = splitForSpeech(text).join(' ')
  assert.ok(!joined.includes('__MAP_PLACES__'))
  assert.ok(!joined.includes('lat'))
  assert.match(joined, /Here are two places\./)
  assert.match(joined, /Enjoy\./)
  assert.deepEqual(splitForSpeech('Timer set.\n__TIMER__:60:tea'), ['Timer set.'])
})

test('empty, whitespace-only and markers-only replies give no pieces', () => {
  assert.deepEqual(splitForSpeech(''), [])
  assert.deepEqual(splitForSpeech('   \n  '), [])
  assert.deepEqual(splitForSpeech('__TIMER__:30:eggs'), [])
})

test('there is a ceiling on how much is read in one go', () => {
  const chunks = splitForSpeech('Sentence number one. '.repeat(500))
  assert.ok(chunks.join(' ').length <= 3100)
})
