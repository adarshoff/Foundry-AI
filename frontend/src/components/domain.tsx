import { AlertTriangle, CheckCircle2, ExternalLink, FileSpreadsheet, FileText, HelpCircle, ShieldCheck, ShieldX } from 'lucide-react'
import type { ReactNode } from 'react'
import { api } from '@/lib/api'
import type { ControlPlanRecord, CoverageClass, FMEARecord, Issue, Provenance, SourceRef } from '@/lib/types'
import { CLASS_META, cn, fieldLabel, providerLabel, sourceLabel } from '@/lib/utils'
import { Badge } from './ui'

const CLASS_ICON: Record<CoverageClass, typeof ShieldCheck> = {
  documented_coverage: ShieldCheck,
  potentially_inadequate: AlertTriangle,
  no_matching_control: ShieldX,
  requires_review: HelpCircle,
}

export function ClassBadge({ value, short }: { value?: CoverageClass | null; short?: boolean }) {
  if (!value) return <Badge>—</Badge>
  const meta = CLASS_META[value]
  const Icon = CLASS_ICON[value]
  return (
    <Badge tone={meta.tone}>
      <Icon className="h-3 w-3" aria-hidden /> {short ? meta.short : meta.label}
    </Badge>
  )
}

export function ProvenanceTag({ p, prefix }: { p?: Provenance | null; prefix?: string }) {
  if (!p) return null
  const tone = p.fallback_reason ? 'warn' : p.provider === 'gemini' ? 'brand' : 'neutral'
  return (
    <Badge tone={tone} title={p.fallback_reason ? `Gemini fallback: ${p.fallback_reason}` : undefined}>
      {prefix && <span className="opacity-70">{prefix}</span>} {providerLabel(p)}
      {p.fallback_reason && ' (fallback)'}
    </Badge>
  )
}

export function IssueList({ issues }: { issues: Issue[] }) {
  const shown = issues.filter(i => i.level !== 'info')
  const info = issues.filter(i => i.level === 'info')
  if (!issues.length) return <p className="flex items-center gap-1.5 text-sm text-ok"><CheckCircle2 className="h-4 w-4" /> No issues detected by deterministic checks.</p>
  return (
    <ul className="space-y-1.5">
      {[...shown, ...info].map((i, n) => (
        <li key={n} className="flex items-start gap-2 text-sm">
          <Badge tone={i.level === 'blocking' ? 'bad' : i.level === 'warning' ? 'warn' : 'neutral'} className="mt-0.5 shrink-0 font-mono text-[10px] uppercase">
            {i.level}
          </Badge>
          <span className="text-text">{i.message}</span>
        </li>
      ))}
    </ul>
  )
}

export function SourceLink({ projectId, src }: { projectId: string; src: SourceRef }) {
  const Icon = src.sheet != null ? FileSpreadsheet : FileText
  const url = api.documentFileUrl(projectId, src.document_id) + (src.page ? `#page=${src.page}` : '')
  return (
    <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs text-brand hover:underline">
      <Icon className="h-3.5 w-3.5" aria-hidden /> {sourceLabel(src)} <ExternalLink className="h-3 w-3" aria-hidden />
    </a>
  )
}

/** Field table for a record. Missing values are explicitly shown as "Not documented". */
export function RecordFields({ record, fields, highlight = [] }: {
  record: FMEARecord | ControlPlanRecord
  fields: string[]
  highlight?: string[]
}) {
  const rec = record as unknown as Record<string, unknown>
  return (
    <dl className="grid grid-cols-[minmax(7rem,auto)_1fr] gap-x-3 gap-y-1 text-sm">
      {fields.map(f => {
        const v = rec[f]
        const missing = v === null || v === undefined || v === ''
        return (
          <div key={f} className="contents">
            <dt className="text-xs leading-6 text-muted">{fieldLabel(f)}</dt>
            <dd className={cn('leading-6', highlight.includes(f) && 'rounded bg-warn-bg px-1.5 text-warn',
              missing && !highlight.includes(f) && 'text-subtle italic')}>
              {missing ? 'Not documented' : String(v)}
              {record.corrected_fields?.includes(f) && <Badge className="ml-1.5" tone="info">corrected</Badge>}
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

export function EvidenceQuote({ label, children }: { label: string; children: ReactNode }) {
  return (
    <figure className="rounded-md border-l-2 border-brand bg-surface-2 px-3 py-2">
      <figcaption className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">{label}</figcaption>
      <blockquote className="font-mono text-xs leading-relaxed text-text">{children}</blockquote>
    </figure>
  )
}

export function Disclaimer({ children }: { children: ReactNode }) {
  return <p className="text-xs text-subtle">{children}</p>
}
