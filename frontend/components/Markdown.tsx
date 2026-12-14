'use client'

import { memo, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Check, Copy } from 'lucide-react'
import { safeHref } from '@/lib/markdown-text'

// Chat replies as formatted text (UI pass A2). Safe by construction: no raw HTML (no rehype-raw; HTML in a reply is shown as text),
// links only for http(s)/mailto and always in a new tab with noopener, images never loaded (a reply could otherwise make the browser fetch
// any URL), tables scroll sideways inside the bubble, code blocks get a copy button.

function textOf(node: unknown): string {
  const n = node as { type?: string; value?: string; children?: unknown[] }
  if (!n) return ''
  if (n.type === 'text') return n.value || ''
  return (n.children || []).map(textOf).join('')
}

function CodeBlock({ code, language, children }: { code: string; language: string; children: ReactNode }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try { await navigator.clipboard.writeText(code); setCopied(true); setTimeout(() => setCopied(false), 1500) } catch {}
  }
  return (
    <div className="my-3 overflow-hidden rounded-lg border border-jarvis-border bg-jarvis-bg">
      <div className="flex items-center justify-between border-b border-jarvis-border pl-3">
        <span className="font-mono text-xs text-jarvis-muted">{language || 'code'}</span>
        <button onClick={copy} aria-label={copied ? 'Copied' : 'Copy code'} title="Copy code"
          className="flex h-11 min-w-[44px] items-center justify-center gap-2 px-3 text-xs text-jarvis-muted transition-colors hover:text-jarvis-text">
          {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}{copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-sm leading-6 text-jarvis-text">{children}</pre>
    </div>
  )
}

const components: Components = {
  p: ({ children }) => <p className="my-2 first:mt-0 last:mb-0">{children}</p>,
  h1: ({ children }) => <h3 className="mb-2 mt-4 text-lg font-semibold first:mt-0">{children}</h3>,
  h2: ({ children }) => <h3 className="mb-2 mt-4 text-base font-semibold first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mb-1 mt-3 font-semibold first:mt-0">{children}</h4>,
  h4: ({ children }) => <h4 className="mb-1 mt-3 font-semibold first:mt-0">{children}</h4>,
  ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-6">{children}</ul>,
  ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-6">{children}</ol>,
  li: ({ children }) => <li className="pl-1">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold text-jarvis-text">{children}</strong>,
  blockquote: ({ children }) => <blockquote className="my-2 border-l-2 border-jarvis-border-strong pl-3 text-jarvis-muted">{children}</blockquote>,
  hr: () => <hr className="my-4 border-jarvis-border" />,
  a: ({ href, children }) => {
    const safe = safeHref(href)
    if (!safe) return <span>{children}</span>
    return <a href={safe} target="_blank" rel="noopener noreferrer nofollow" className="text-jarvis-link underline underline-offset-2 hover:text-jarvis-text">{children}</a>
  },
  img: ({ alt }) => <span className="text-jarvis-muted">{alt ? `[image: ${alt}]` : '[image]'}</span>,
  table: ({ children }) => (
    <div className="my-3 overflow-x-auto rounded-lg border border-jarvis-border" role="region" aria-label="Table" tabIndex={0}>
      <table className="w-full border-collapse text-left text-sm">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-jarvis-raised">{children}</thead>,
  th: ({ children, style }) => <th style={style} className="whitespace-nowrap border-b border-jarvis-border px-3 py-2 font-semibold">{children}</th>,
  td: ({ children, style }) => <td style={style} className="border-b border-jarvis-border px-3 py-2 align-top">{children}</td>,
  pre: ({ node, children }) => {
    const code = (node?.children?.[0] ?? null) as { properties?: { className?: string[] } } | null
    const language = (code?.properties?.className || []).find(c => c.startsWith('language-'))?.slice(9) || ''
    return <CodeBlock code={textOf(node).replace(/\n$/, '')} language={language}>{children}</CodeBlock>
  },
  code: ({ className, children }) => className?.startsWith('language-') || /\n/.test(String(children))
    ? <code>{children}</code>
    : <code className="rounded bg-jarvis-raised px-1 font-mono text-[0.9em]">{children}</code>,
}

export const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="min-w-0 break-words">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components} urlTransform={url => safeHref(url) ?? ''}>{text}</ReactMarkdown>
    </div>
  )
})
