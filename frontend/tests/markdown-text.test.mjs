import test from 'node:test'
import assert from 'node:assert/strict'
import { plainText, safeHref } from '../lib/markdown-text.ts'

test('plain text keeps the words and drops the markdown marks (copy and read-aloud use it)', () => {
  const md = [
    '## Your week', '', '**Monday** and *Tuesday*: `npm test`', '- 09:00 Stand-up', '1. First', '> quoted',
    '', '| Day | Meetings |', '|---|:---:|', '| Mon | 2 |', '', '```python', 'print("hi")', '```', '', 'See [the doc](https://example.com/doc) ~~not this~~.',
  ].join('\n')
  assert.equal(plainText(md), [
    'Your week', '', 'Monday and Tuesday: npm test', '- 09:00 Stand-up', '1. First', 'quoted',
    '', 'Day | Meetings', 'Mon | 2', '', 'print("hi")', '', 'See the doc not this.',
  ].join('\n'))
})

test('plain text leaves ordinary punctuation alone', () => {
  assert.equal(plainText('2 * 3 = 6, and a_b_c stays; price: $5.'), '2 * 3 = 6, and a_b_c stays; price: $5.')
  assert.equal(plainText(''), '')
})

test('only web and mail links are clickable', () => {
  assert.equal(safeHref('https://example.com/a?b=1'), 'https://example.com/a?b=1')
  assert.equal(safeHref('http://example.com'), 'http://example.com')
  assert.equal(safeHref('mailto:a@example.com'), 'mailto:a@example.com')
  for (const bad of ['javascript:alert(1)', 'JAVASCRIPT:alert(1)', ' javascript:alert(1)', 'data:text/html,x', 'vbscript:x', 'file:///etc/passwd', '/relative', '#top', '']) {
    assert.equal(safeHref(bad), null, bad)
  }
})
