import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

// WCAG 2.x contrast ratio. AA needs 4.5:1 for normal text (3:1 for large text and UI components).
const luminance = (hex) => {
  const channel = (c) => { const v = c / 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }
  const n = parseInt(hex.replace('#', ''), 16)
  return 0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255)
}
const ratio = (a, b) => { const [x, y] = [luminance(a), luminance(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05) }

const require = createRequire(import.meta.url)
const { theme } = require('../tailwind.config.js')
const jarvis = theme.extend.colors.jarvis

test('the app palette meets AA for the text it is used for', () => {
  assert.ok(ratio('#ffffff', jarvis.accent) >= 4.5, `white on accent ${ratio('#ffffff', jarvis.accent).toFixed(2)}`)          // user bubbles, Send
  assert.ok(ratio(jarvis.muted, jarvis.bg) >= 4.5, `muted on bg ${ratio(jarvis.muted, jarvis.bg).toFixed(2)}`)
  assert.ok(ratio(jarvis.muted, jarvis.surface) >= 4.5, `muted on surface ${ratio(jarvis.muted, jarvis.surface).toFixed(2)}`)
  assert.ok(ratio(jarvis.text, jarvis.bg) >= 7, 'body text on bg')
})

test('the login page colours meet AA on the dark card (#111827)', () => {
  const card = '#111827'
  const pairs = {
    'subtitle (text-gray-400 #9ca3af)': ['#9ca3af', card],
    'input labels / messages (#d1d5db)': ['#d1d5db', card],
    'input placeholder (#9ca3af)': ['#9ca3af', card],
    'links (#93c5fd)': ['#93c5fd', card],
    'primary button text (white on #2563eb)': ['#ffffff', '#2563eb'],
  }
  for (const [name, [fg, bg]] of Object.entries(pairs)) assert.ok(ratio(fg, bg) >= 4.5, `${name}: ${ratio(fg, bg).toFixed(2)}`)
})

test('the colours that FAILED the audit are still known to fail (guards the helper itself)', () => {
  assert.ok(ratio('#6b7280', '#111827') < 4.5)       // 3.66 in the audit
  assert.ok(ratio('#ffffff', '#3b82f6') < 4.5)       // 3.67 in the audit
})
