'use client'
// Settings building blocks (UI pass D2): 56px rows, a real switch, status dots on one column, placeholders the height of the rows they
// stand in for. Tokens only (tailwind.config.js).
import Link from 'next/link'
import { ChevronRight } from 'lucide-react'
import type { ReactNode } from 'react'

export const button = 'inline-flex min-h-11 min-w-[44px] items-center justify-center rounded-lg border border-jarvis-border-strong px-4 text-sm text-jarvis-text transition-colors hover:bg-jarvis-raised disabled:opacity-50'
export const primaryButton = 'inline-flex min-h-11 min-w-[44px] items-center justify-center rounded-lg bg-jarvis-accent px-4 text-sm font-semibold text-white transition-colors hover:bg-jarvis-accent-dim disabled:opacity-50'
export const dangerText = 'inline-flex min-h-11 items-center rounded-lg px-1 text-sm text-jarvis-danger transition-colors hover:underline disabled:opacity-50'

export type DotKind = 'connected' | 'needs_reconnect' | 'not_connected'
const DOT = { connected: 'bg-jarvis-success', needs_reconnect: 'bg-jarvis-warning', not_connected: 'bg-jarvis-border-strong' } as const
export const DOT_LABEL = { connected: 'Connected', needs_reconnect: 'Reconnect needed', not_connected: 'Not connected' } as const

export function StatusDot({ kind }: { kind: DotKind }) {
  return <span role="img" aria-label={DOT_LABEL[kind]} className={`h-3 w-3 shrink-0 rounded-full ${DOT[kind]}`} />
}

export function Group({ title, note, children }: { title?: string; note?: string; children: ReactNode }) {
  return (
    <section className="mt-6 first:mt-0">
      {title && <h3 className="px-1 pb-2 text-xs font-semibold text-jarvis-muted">{title}</h3>}
      <div className="divide-y divide-jarvis-border overflow-hidden rounded-xl border border-jarvis-border bg-jarvis-surface">{children}</div>
      {note && <p className="px-1 pt-2 text-xs text-jarvis-muted">{note}</p>}
    </section>
  )
}

interface RowProps { label: ReactNode; detail?: ReactNode; dot?: DotKind; icon?: ReactNode; action?: ReactNode; children?: ReactNode }

function RowBody({ label, detail, dot, icon, children }: RowProps) {
  return (
    <>
      {icon && <span className="flex w-6 shrink-0 justify-center text-jarvis-muted" aria-hidden="true">{icon}</span>}
      {dot && <StatusDot kind={dot} />}
      <div className="min-w-0 flex-1 py-2">
        <div className="text-base text-jarvis-text">{label}</div>
        {detail && <div className="text-sm text-jarvis-muted">{detail}</div>}
        {children}
      </div>
    </>
  )
}

/** A 56px row: dot or icon, label, a muted detail line, and one action on the right. */
export function Row(p: RowProps) {
  return (
    <div className="flex min-h-14 items-center gap-3 px-4">
      <RowBody {...p} />
      {p.action}
    </div>
  )
}

/** A row that opens a screen: the whole row is the link, with a chevron. */
export function LinkRow({ href, current, ...p }: RowProps & { href: string; current?: boolean }) {
  return (
    <Link href={href} aria-current={current ? 'page' : undefined}
      className={`flex min-h-14 items-center gap-3 px-4 transition-colors hover:bg-jarvis-raised ${current ? 'bg-jarvis-raised' : ''}`}>
      <RowBody {...p} />
      {p.action}
      <ChevronRight size={18} className="shrink-0 text-jarvis-muted" aria-hidden="true" />
    </Link>
  )
}

/** An on/off switch (role="switch"); the whole row is the 44px+ target. */
export function SwitchRow({ label, detail, checked, onChange, disabled }: { label: string; detail?: string; checked: boolean; onChange: (on: boolean) => void; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}
      className="flex min-h-14 w-full items-center gap-3 px-4 text-left transition-colors hover:bg-jarvis-raised disabled:opacity-50">
      <span className="min-w-0 flex-1 py-2">
        <span className="block text-base text-jarvis-text">{label}</span>
        {detail && <span className="block text-sm text-jarvis-muted">{detail}</span>}
      </span>
      <span aria-hidden="true" className={`relative h-7 w-12 shrink-0 rounded-full transition-colors ${checked ? 'bg-jarvis-accent' : 'bg-jarvis-border-strong'}`}>
        <span className={`absolute top-1 h-5 w-5 rounded-full bg-white transition-all ${checked ? 'left-6' : 'left-1'}`} />
      </span>
    </button>
  )
}

export function Failed({ what, retry }: { what: string; retry: () => void }) {
  return (
    <div className="flex min-h-14 items-center gap-3 px-4">
      <p role="alert" className="flex-1 py-2 text-sm text-jarvis-danger">{what}: couldn&apos;t check.</p>
      <button className={button} onClick={retry}>Retry</button>
    </div>
  )
}

/** Placeholders while a group loads: the same 56px height as the rows, so nothing jumps when they arrive. */
export function SkeletonRows({ count = 1 }: { count?: number }) {
  return (
    <>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} aria-hidden="true" className="flex min-h-14 items-center gap-3 px-4">
          <span className="h-3 w-3 rounded-full bg-jarvis-raised" />
          <span className="h-4 w-1/3 animate-pulse rounded bg-jarvis-raised" />
        </div>
      ))}
    </>
  )
}
