import test from 'node:test'
import assert from 'node:assert/strict'
import { parseDeepAnswer, safeUrl, isDeepEnabled } from '../lib/deep.ts'

const ANSWER = `Python was first released in 1991 [1].

Sources:
1. [Python (programming language) - Wikipedia](https://en.wikipedia.org/wiki/Python_(programming_language))
2. [History [archive]](https://example.com/a?b=(c))

Not verified or limited: 2 pages could not be read.`

test('splits an answer into body, sources and the not-verified line', () => {
  const p = parseDeepAnswer(ANSWER)
  assert.equal(p.body, 'Python was first released in 1991 [1].')
  assert.equal(p.sources.length, 2)
  assert.equal(p.sources[0].url, 'https://en.wikipedia.org/wiki/Python_(programming_language)')   // parentheses in the URL survive
  assert.equal(p.sources[1].title, 'History [archive]')
  assert.equal(p.tail, 'Not verified or limited: 2 pages could not be read.')
})

test('an ordinary reply has no sources block', () => {
  assert.equal(parseDeepAnswer('Sure, it is 4.'), null)
  assert.equal(parseDeepAnswer('I couldn\'t find that in sources I could read and check. I searched for: x.'), null)
})

test('only http and https links become clickable', () => {
  assert.equal(safeUrl('javascript:alert(1)'), null)
  assert.equal(safeUrl('data:text/html,<script>'), null)
  assert.equal(safeUrl('not a url'), null)
  assert.equal(safeUrl('https://a.example/x'), 'https://a.example/x')
  const evil = parseDeepAnswer('Body.\n\nSources:\n1. [x](javascript:alert(1))')
  assert.equal(evil, null)
})

test('the Deep feature flag is off unless explicitly on', () => {
  for (const v of [undefined, '', '0', 'false', 'no']) assert.equal(isDeepEnabled(v), false)
  for (const v of ['1', 'true', 'ON', ' yes ']) assert.equal(isDeepEnabled(v), true)
})
