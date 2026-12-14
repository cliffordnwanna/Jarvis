// Design tokens (UI pass A1, tailwind.config.js): the UI uses the jarvis-* colour roles, the 12/14/16/20/28 text scale, whole 4px spacing
// steps, weights 400/600 and lucide icons. Anything else is a one-off that drifts; this test names the file and the offending class.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'

const ROOT = path.join(import.meta.dirname, '..')
const files = []
for (const dir of ['app', 'components']) {
  const walk = (d) => { for (const e of fs.readdirSync(d, { withFileTypes: true })) { const p = path.join(d, e.name); e.isDirectory() ? walk(p) : /\.(tsx|ts)$/.test(e.name) && files.push(p) } }
  walk(path.join(ROOT, dir))
}

const PALETTE = 'gray|slate|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose'
const RULES = [
  ['palette colour (use a jarvis-* role)', new RegExp(`\\b(?:text|bg|border|divide|ring|from|via|to|fill|stroke|outline|placeholder)-(?:${PALETTE})-\\d{2,3}\\b`, 'g')],
  ['white/black with opacity (use a jarvis-* role)', /\b(?:text|bg|border|divide|ring)-(?:white|black)\/\d+/g],
  ['pixel text size (use xs/sm/base/lg/title)', /\btext-\[\d+(?:\.\d+)?px\]/g],
  ['text size outside the scale', /\btext-(?:xl|[2-9]xl)\b/g],
  ['half-step spacing (use whole 4px steps)', /\b(?:[a-z-]+:)*(?:p|m|px|py|pt|pb|pl|pr|mx|my|mt|mb|ml|mr|gap|gap-x|gap-y|space-x|space-y|top|left|right|bottom|inset)-(?:0\.5|1\.5|2\.5|3\.5)\b/g],
  ['weight outside 400/600', /\bfont-(?:thin|extralight|light|bold|extrabold|black)\b/g],
  ['emoji in the UI (use a lucide icon)', /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu],
]
// Raw colours are allowed only where Tailwind cannot reach: Leaflet's marker HTML and the PWA theme colour.
const HEX_ALLOWED = new Set(['components/MapWidget.tsx', 'app/layout.tsx'])

test('the UI uses design tokens only', () => {
  const problems = []
  for (const file of files) {
    const rel = path.relative(ROOT, file).replaceAll('\\', '/')
    const src = fs.readFileSync(file, 'utf8')
    for (const [what, rx] of RULES) for (const m of src.matchAll(rx)) problems.push(`${rel}: ${what}: ${m[0]}`)
    if (!HEX_ALLOWED.has(rel)) for (const m of src.matchAll(/#[0-9a-fA-F]{6}\b/g)) problems.push(`${rel}: raw hex colour: ${m[0]}`)
  }
  assert.deepEqual(problems, [])
})

test('lib/tokens.json defines every colour role the UI uses, and tailwind reads it', () => {
  const roles = JSON.parse(fs.readFileSync(path.join(ROOT, 'lib', 'tokens.json'), 'utf8')).colors
  const used = new Set()
  for (const file of files) for (const m of fs.readFileSync(file, 'utf8').matchAll(/\bjarvis-([a-z-]+?)(?=[\s"'`/:)\]]|$)/g)) used.add(m[1])
  assert.deepEqual([...used].filter(role => !(role in roles)), [])
  assert.match(fs.readFileSync(path.join(ROOT, 'tailwind.config.js'), 'utf8'), /jarvis: require\('\.\/lib\/tokens\.json'\)\.colors/)
})
