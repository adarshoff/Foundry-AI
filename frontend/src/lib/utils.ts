import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'
import type { CoverageClass, Finding, Provenance, SourceRef } from './types'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export const CLASS_META: Record<CoverageClass, { label: string; short: string; tone: 'ok' | 'warn' | 'bad' | 'info'; color: string; rank: number }> = {
  no_matching_control: { label: 'No matching control', short: 'No control', tone: 'bad', color: 'var(--bad)', rank: 0 },
  potentially_inadequate: { label: 'Potentially inadequate', short: 'Inadequate', tone: 'warn', color: 'var(--warn)', rank: 1 },
  requires_review: { label: 'Requires engineering review', short: 'Review', tone: 'info', color: 'var(--info)', rank: 2 },
  documented_coverage: { label: 'Documented coverage', short: 'Documented', tone: 'ok', color: 'var(--ok)', rank: 3 },
}

export const CLASSES = Object.keys(CLASS_META) as CoverageClass[]

export function sourceLabel(src?: SourceRef | null): string {
  if (!src) return '—'
  if (src.sheet != null) return `${src.document_name} › ${src.sheet} › row ${src.row}`
  const parts = [src.document_name]
  if (src.page != null) parts.push(`p.${src.page}`)
  if (src.row != null) parts.push(`row ${src.row}`)
  return parts.join(' › ')
}

export function providerLabel(p?: Provenance | null): string {
  if (!p) return 'unknown'
  switch (p.provider) {
    case 'gemini': return `Gemini${p.model ? ` · ${p.model}` : ''}`
    case 'local_rules': return 'Local rules adapter'
    case 'deterministic': return 'Deterministic rules'
    case 'keyword': return 'Keyword baseline'
    default: return 'Engineer'
  }
}

export function fieldLabel(field: string): string {
  const map: Record<string, string> = {
    record_id: 'ID', process_step: 'Process step', component_id: 'Component', failure_mode: 'Failure mode',
    failure_effect: 'Effect', potential_cause: 'Cause', severity: 'S', occurrence: 'O', detection: 'D',
    prevention_controls: 'Prevention controls', detection_controls: 'Detection controls',
    recommended_actions: 'Recommended actions', characteristic: 'Characteristic', control_method: 'Method',
    acceptance_criteria: 'Acceptance criteria', frequency: 'Frequency', responsible_role: 'Responsible',
    reaction_plan: 'Reaction plan', linked_equipment: 'Equipment',
  }
  return map[field] ?? field.replace(/_/g, ' ')
}

export function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export function pct(x?: number | null, digits = 0): string {
  return x == null ? '—' : `${(x * 100).toFixed(digits)}%`
}

// ---------------------------------------------------------------------------
// Control-documentation checklist, derived from deterministic audit issues.
// ---------------------------------------------------------------------------

export type CheckState = 'ok' | 'partial' | 'missing' | 'na'

export const CHECK_META: Record<CheckState, { label: string; color: string }> = {
  ok: { label: 'Documented', color: 'var(--ok)' },
  partial: { label: 'Ambiguous / needs review', color: 'var(--info)' },
  missing: { label: 'Missing', color: 'var(--bad)' },
  na: { label: 'No related control', color: 'var(--border)' },
}

export const CHECK_COLUMNS = [
  { key: 'link', label: 'Control' },
  { key: 'control_method', label: 'Method' },
  { key: 'acceptance_criteria', label: 'Limits' },
  { key: 'frequency', label: 'Frequency' },
  { key: 'reaction_plan', label: 'Reaction' },
  { key: 'process_step', label: 'Step' },
] as const

export function coverageChecks(f: Finding): { key: string; label: string; state: CheckState }[] {
  const related = f.links.filter(l => l.relation !== 'unrelated')
  const linkState: CheckState = related.some(l => l.relation === 'addresses') ? 'ok' : related.length ? 'partial' : 'missing'
  return CHECK_COLUMNS.map(({ key, label }) => {
    if (key === 'link') return { key, label, state: linkState }
    if (!f.primary_control_id) return { key, label, state: 'na' as CheckState }
    const issues = f.issues.filter(i => i.record_id === f.primary_control_id && i.field === key)
    let state: CheckState = 'ok'
    if (issues.some(i => i.code === 'CONTROL_MISSING_FIELD')) state = 'missing'
    else if (issues.length) state = 'partial'
    return { key, label, state }
  })
}

/** Numeric sort key for process steps like "OP30 Bolting". */
export function stepOrder(step?: string | null): number {
  const m = step?.match(/(?:op|step|st)\s*[-#.:]?\s*(\d+)/i) ?? step?.match(/^\s*(\d+)/)
  return m ? Number(m[1]) : Number.MAX_SAFE_INTEGER
}

/** Collapse per-page messages that differ only in the page number: "page 1 table 1: X" … "page 108 table 1: X"
 *  becomes "pages 1–108 (108 tables): X". Other messages are kept as they are, in order. */
export function groupPageMessages(messages: string[]): string[] {
  const groups = new Map<string, number[]>()
  const out: (string | { key: string })[] = []
  for (const m of messages) {
    const hit = /^page (\d+) table \d+: (.*)$/.exec(m)
    if (!hit) { out.push(m); continue }
    const key = hit[2]
    if (!groups.has(key)) { groups.set(key, []); out.push({ key }) }
    groups.get(key)!.push(Number(hit[1]))
  }
  return out.map(o => {
    if (typeof o === 'string') return o
    const pages = groups.get(o.key)!
    if (pages.length === 1) return `page ${pages[0]}: ${o.key}`
    const lo = Math.min(...pages), hi = Math.max(...pages)
    return `pages ${lo}–${hi} (${pages.length} tables): ${o.key}`
  })
}
