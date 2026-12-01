// Splits a reply into pieces for read-aloud so playback can START after the first short piece is synthesised and the next piece
// can be fetched while the current one plays. (A single clip makes the user wait for the whole reply to be synthesised first.)
// Pure logic, unit-tested with node. The server still cleans markdown/URLs from each piece; the app's own sentinels are removed
// here first because their JSON can contain sentence punctuation that would split them in the middle.

const SENTINELS = [
  /\s*__TIMER__:\d+(?:\.\d+)?:[^\n]+/gm,
  /\s*__MAP_PLACES__:\[[\s\S]+?\](?:\n|$)/gm,
  /\s*__MAP_ROUTE__:\{[\s\S]+?\}(?:\n|$)/gm,
]

export interface ChunkOptions {
  firstMax?: number   // the first piece is kept short so audio starts quickly
  max?: number        // later pieces are packed up to this size (fewer requests)
  totalMax?: number   // never read more than this much in one go
}

export function splitForSpeech(text: string, opts: ChunkOptions = {}): string[] {
  const firstMax = opts.firstMax ?? 140
  const max = opts.max ?? 380
  const totalMax = opts.totalMax ?? 3000
  let cleaned = text
  for (const pattern of SENTINELS) cleaned = cleaned.replace(pattern, '')
  cleaned = cleaned.trim().slice(0, totalMax)
  if (!cleaned) return []

  // Sentences end at . ! ? followed by space, or at a line break. Very long sentences are cut at a comma or space.
  const sentences: string[] = []
  for (const part of cleaned.split(/(?<=[.!?])\s+|\n+/)) {
    let rest = part.trim()
    while (rest.length > max) {
      const cut = Math.max(rest.lastIndexOf(', ', max), rest.lastIndexOf(' ', max))
      const at = cut > max / 2 ? cut + 1 : max
      sentences.push(rest.slice(0, at).trim())
      rest = rest.slice(at).trim()
    }
    if (rest) sentences.push(rest)
  }

  const chunks: string[] = []
  let current = ''
  for (const sentence of sentences) {
    const limit = chunks.length === 0 ? firstMax : max
    if (!current) {
      current = sentence
    } else if (current.length + 1 + sentence.length <= limit && chunks.length > 0) {
      current += ' ' + sentence               // later pieces pack several sentences
    } else {
      chunks.push(current)
      current = sentence
    }
    if (chunks.length === 0 && current.length >= Math.min(firstMax, 60)) {   // first piece: one sentence is enough to start
      chunks.push(current)
      current = ''
    }
  }
  if (current) chunks.push(current)
  return chunks
}
