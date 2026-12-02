// Deep research answers end with a "Sources:" list of markdown links. The chat renders plain text (it strips markdown), which would hide the
// links, and the links are the evidence trail. This turns that block into safe anchors; everything else stays plain text.

export interface DeepSource { n: number; title: string; url: string }
export interface DeepAnswer { body: string; sources: DeepSource[]; tail: string }

/** Only web links are ever made clickable: never javascript:, data:, or anything else a page title could smuggle in. */
export function safeUrl(url: string): string | null {
  try {
    const u = new URL(url)
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.toString() : null
  } catch { return null }
}

/** Splits "answer\n\nSources:\n1. [Title](https://...)\n\nNot verified or limited: ..." into its parts, or null if there is no Sources block. */
export function parseDeepAnswer(text: string): DeepAnswer | null {
  const at = text.indexOf('\n\nSources:\n')
  if (at < 0) return null
  const body = text.slice(0, at).trim()
  const rest = text.slice(at + '\n\nSources:\n'.length)
  const lines = rest.split('\n')
  const sources: DeepSource[] = []
  let i = 0
  for (; i < lines.length; i++) {
    const m = lines[i].match(/^(\d{1,2})\.\s+\[(.*)\]\((https?:\/\/\S+)\)\s*$/)    // greedy: a title or URL may itself contain brackets or parentheses
    if (!m) break
    const url = safeUrl(m[3])
    if (!url) continue
    sources.push({ n: Number(m[1]), title: m[2].trim() || new URL(url).hostname, url })
  }
  if (!sources.length) return null
  return { body, sources, tail: lines.slice(i).join('\n').trim() }
}

export function isDeepEnabled(flag: string | undefined): boolean {
  return ['1', 'true', 'on', 'yes'].includes((flag || '').trim().toLowerCase())
}
