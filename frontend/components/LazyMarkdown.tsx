'use client'

import { useEffect, useState, type ComponentType } from 'react'

// The markdown renderer (react-markdown + remark-gfm, about 48 kB) is loaded after the page, not with it, so the chat opens as fast as
// before UI pass A2. Until it arrives (a fraction of a second, once per visit) a reply shows as plain wrapped text.
type MarkdownProps = { text: string }
let loaded: ComponentType<MarkdownProps> | null = null
let loading: Promise<ComponentType<MarkdownProps>> | null = null

function load() {
  loading ??= import('@/components/Markdown').then(m => (loaded = m.Markdown))
  return loading
}

export function LazyMarkdown({ text }: MarkdownProps) {
  const [Markdown, setMarkdown] = useState<ComponentType<MarkdownProps> | null>(() => loaded)
  useEffect(() => {
    if (Markdown) return
    let alive = true
    load().then(m => { if (alive) setMarkdown(() => m) }).catch(() => {})
    return () => { alive = false }
  }, [Markdown])
  return Markdown ? <Markdown text={text} /> : <div className="whitespace-pre-wrap">{text}</div>
}
