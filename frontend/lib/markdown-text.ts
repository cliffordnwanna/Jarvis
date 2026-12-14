// Markdown helpers for chat replies. Pure; unit-tested with node.

/** A link target the app will make clickable: web and mail only. Anything else (javascript:, data:, relative paths) is not a link. */
export function safeHref(href: string | null | undefined): string | null {
  const h = (href || '').trim()
  return /^(https?:\/\/|mailto:)/i.test(h) ? h : null
}

/** The reply as plain text, for Copy and read-aloud: the words without markdown marks. Tables become "a | b" rows; code keeps its text. */
export function plainText(md: string): string {
  const out: string[] = []
  let inFence = false
  for (const raw of (md || '').split('\n')) {
    if (/^\s*(```|~~~)/.test(raw)) { inFence = !inFence; continue }
    if (inFence) { out.push(raw); continue }
    let line = raw
    if (/^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line)) continue      // a table's |---|---| row
    if (/^\s*\|.*\|\s*$/.test(line)) line = line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim()).join(' | ')
    line = line
      .replace(/^\s{0,3}#{1,6}\s+/, '')                       // headings
      .replace(/^\s{0,3}>\s?/, '')                            // quotes
      .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')               // images: their text
      .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')                // links: their text
      .replace(/(\*\*|__)(?=\S)([\s\S]*?\S)\1/g, '$2')        // bold
      .replace(/(^|[^\w*])\*(?=\S)([^*\n]*?\S)\*(?!\w)/g, '$1$2')   // italic *x* (not 2 * 3)
      .replace(/~~(?=\S)([\s\S]*?\S)~~/g, '$1')               // strikethrough
      .replace(/`([^`]+)`/g, '$1')                            // inline code
    out.push(line)
  }
  return out.join('\n').replace(/\n{3,}/g, '\n\n').trim()
}
