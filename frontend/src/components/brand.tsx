/* Visual language: gear mark, andon lamps, segmented ring gauge, checklist lamps. */
import { useState } from 'react'
import type { CoverageClass } from '@/lib/types'
import { CHECK_META, CLASS_META, CLASSES, cn, type CheckState } from '@/lib/utils'

/** Four-segment gear: Foundry mark built from the Google palette. */
export function GearMark({ size = 32, spin = false }: { size?: number; spin?: boolean }) {
  const teeth = Array.from({ length: 8 }, (_, i) => i * 45)
  const colors = ['var(--g-blue)', 'var(--g-red)', 'var(--g-yellow)', 'var(--g-green)']
  return (
    <svg width={size} height={size} viewBox="0 0 40 40" aria-hidden>
      <g className={spin ? 'spin-slow' : undefined}>
        {teeth.map((a, i) => (
          <rect key={a} x="17" y="1.5" width="6" height="8" rx="1.5" fill={colors[Math.floor(i / 2)]} transform={`rotate(${a} 20 20)`} />
        ))}
        {colors.map((c, i) => {
          const r = 13
          const a0 = (i * Math.PI) / 2 - Math.PI / 2
          const a1 = a0 + Math.PI / 2
          const p = (a: number) => `${20 + r * Math.cos(a)} ${20 + r * Math.sin(a)}`
          return <path key={c} d={`M ${p(a0 + 0.06)} A ${r} ${r} 0 0 1 ${p(a1 - 0.06)}`} stroke={c} strokeWidth="7" fill="none" />
        })}
      </g>
      <circle cx="20" cy="20" r="4.5" fill="var(--surface)" stroke="var(--text)" strokeWidth="1.5" />
    </svg>
  )
}

export function Lamp({ color, pulse, size = 10, className, title }: { color: string; pulse?: boolean; size?: number; className?: string; title?: string }) {
  return (
    <span
      title={title}
      className={cn('lamp inline-block shrink-0 rounded-full', pulse && 'lamp-pulse', className)}
      style={{ width: size, height: size, background: color, color }}
    />
  )
}

export function ClassLamp({ value, pulse, size }: { value: CoverageClass; pulse?: boolean; size?: number }) {
  return <Lamp color={CLASS_META[value].color} pulse={pulse} size={size} title={CLASS_META[value].label} />
}

/** Segmented donut: one arc per coverage class. Hovering a segment reveals its count. */
export function CoverageRing({ counts, total, size = 180, onSelect }: {
  counts: Record<CoverageClass, number>
  total: number
  size?: number
  onSelect?: (c: CoverageClass) => void
}) {
  const [hover, setHover] = useState<CoverageClass | null>(null)
  const r = 70
  const C = 2 * Math.PI * r
  const gap = total > 1 ? 4 : 0
  let offset = 0
  const order: CoverageClass[] = ['documented_coverage', 'requires_review', 'potentially_inadequate', 'no_matching_control']
  const documented = counts.documented_coverage ?? 0
  const shown = hover ?? 'documented_coverage'
  const n = hover ? counts[hover] : documented
  return (
    <div className="relative" style={{ width: size, height: size }}>
      <svg viewBox="0 0 180 180" width={size} height={size} role="img" aria-label={`Documented coverage ${total ? Math.round((100 * documented) / total) : 0}%`}>
        <circle cx="90" cy="90" r={r} fill="none" stroke="var(--surface-2)" strokeWidth="16" />
        {/* tick marks like an instrument dial */}
        {Array.from({ length: 40 }, (_, i) => (
          <line key={i} x1="90" y1="4" x2="90" y2={i % 5 ? 8 : 11} stroke="var(--border)" strokeWidth="1.2" transform={`rotate(${i * 9} 90 90)`} />
        ))}
        {total > 0 && order.map(c => {
          const len = (C * (counts[c] ?? 0)) / total
          if (!len) return null
          const seg = (
            <circle
              key={c} cx="90" cy="90" r={r} fill="none" stroke={CLASS_META[c].color}
              strokeWidth={hover === c ? 22 : 16} strokeDasharray={`${Math.max(len - gap, 1)} ${C}`}
              strokeDashoffset={-offset} transform="rotate(-90 90 90)" strokeLinecap="butt"
              className="cursor-pointer transition-[stroke-width] duration-200"
              onMouseEnter={() => setHover(c)} onMouseLeave={() => setHover(null)} onClick={() => onSelect?.(c)}
            >
              <title>{`${CLASS_META[c].label}: ${counts[c]} of ${total}`}</title>
            </circle>
          )
          offset += len
          return seg
        })}
      </svg>
      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
        <div className="font-display text-4xl font-semibold tabular-nums">{total ? Math.round((100 * n) / total) : 0}<span className="text-xl text-muted">%</span></div>
        <div className="mt-0.5 max-w-24 text-[11px] leading-tight text-muted">{CLASS_META[shown].label}</div>
      </div>
    </div>
  )
}

export function ClassLegend({ counts, onSelect }: { counts: Record<CoverageClass, number>; onSelect?: (c: CoverageClass) => void }) {
  return (
    <ul className="space-y-2">
      {CLASSES.map(c => (
        <li key={c}>
          <button onClick={() => onSelect?.(c)} className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-surface-2">
            <ClassLamp value={c} pulse={c === 'no_matching_control' && counts[c] > 0} />
            <span className="flex-1">{CLASS_META[c].label}</span>
            <span className="font-mono text-sm tabular-nums">{counts[c] ?? 0}</span>
          </button>
        </li>
      ))}
    </ul>
  )
}

/** Row of indicator lamps for the control-documentation checklist. */
export function ChecklistLamps({ checks, labels = false }: { checks: { key: string; label: string; state: CheckState }[]; labels?: boolean }) {
  return (
    <div className={cn('flex flex-wrap items-center', labels ? 'gap-x-4 gap-y-2' : 'gap-1.5')}>
      {checks.map(c => (
        <span key={c.key} className="inline-flex items-center gap-1.5" title={`${c.label}: ${CHECK_META[c.state].label}`}>
          <Lamp color={CHECK_META[c.state].color} size={labels ? 9 : 7} />
          {labels && <span className="text-xs text-muted">{c.label}</span>}
        </span>
      ))}
    </div>
  )
}
