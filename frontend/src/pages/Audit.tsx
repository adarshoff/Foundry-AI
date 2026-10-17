import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Box, CheckCircle2, ClipboardPlus, HelpCircle, Network, Search, ShieldAlert, XCircle } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ClassBadge, Disclaimer, EvidenceQuote, IssueList, ProvenanceTag, RecordFields, SourceLink } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Input, PageHeader, Select, Spinner, Textarea } from '@/components/ui'
import { api } from '@/lib/api'
import { useAudits, useFindings, useProjectId } from '@/lib/hooks'
import type { CoverageClass, FindingView, ReviewStatus } from '@/lib/types'
import { CLASS_META, CLASSES, cn, coverageChecks, fmtDate } from '@/lib/utils'
import { ChecklistLamps, ClassLamp } from '@/components/brand'

const FM_FIELDS = ['process_step', 'component_id', 'failure_mode', 'failure_effect', 'potential_cause', 'prevention_controls', 'detection_controls']
const CP_FIELDS = ['record_id', 'process_step', 'characteristic', 'control_method', 'acceptance_criteria', 'frequency', 'reaction_plan', 'responsible_role']
const REVIEW_LABEL: Record<ReviewStatus, string> = { unreviewed: 'Not reviewed', confirmed: 'Confirmed by engineer', dismissed: 'Dismissed by engineer', needs_info: 'More information needed' }

function FindingDetail({ pid, view }: { pid: string; view: FindingView }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { finding: f, fmea, controls } = view
  const primary = f.primary_control_id ? controls[f.primary_control_id] : null
  const missingFields = f.issues.filter(i => i.record_id === primary?.id && i.field).map(i => i.field!) ?? []
  const [note, setNote] = useState(f.review_note ?? '')
  const review = useMutation({
    mutationFn: (status: ReviewStatus) => api.reviewFinding(pid, f.id, status, note || undefined),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['findings', pid] }); qc.invalidateQueries({ queryKey: ['summary', pid] }) },
  })
  const draft = useMutation({
    mutationFn: () => api.createAction(pid, f.id),
    onSuccess: ca => { qc.invalidateQueries({ queryKey: ['actions', pid] }); navigate(`/p/${pid}/actions?action=${ca.id}`) },
  })
  const related = f.links.filter(l => l.relation !== 'unrelated')
  const unrelated = f.links.filter(l => l.relation === 'unrelated')

  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs text-muted">{f.fmea_key}</span>
              <ClassBadge value={f.classification} />
              {f.risk.high_priority && <Badge tone="bad">High documented risk</Badge>}
              <Badge tone={f.review_status === 'unreviewed' ? 'neutral' : f.review_status === 'confirmed' ? 'ok' : 'info'}>{REVIEW_LABEL[f.review_status]}</Badge>
            </div>
            <h2 className="mt-1.5 text-base font-semibold">{fmea?.failure_mode ?? 'Failure mode not documented'}</h2>
            <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
              <span>S <b className="text-text">{f.risk.severity ?? '—'}</b></span>
              <span>O <b className="text-text">{f.risk.occurrence ?? '—'}</b></span>
              <span>D <b className="text-text">{f.risk.detection ?? '—'}</b></span>
              <span>RPN <b className="text-text">{f.risk.rpn ?? '—'}</b></span>
              <span>Priority score <b className="text-text">{f.priority_score}</b></span>
              <span title={f.risk.basis}>{f.risk.basis}</span>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link to={`/p/${pid}/viewer?run=${f.run_id}&finding=${f.id}`}><Button size="sm"><Box className="h-4 w-4" /> 3D view</Button></Link>
            <Link to={`/p/${pid}/graph?run=${f.run_id}&focus=${encodeURIComponent('fm:' + f.fmea_record_id)}`}><Button size="sm"><Network className="h-4 w-4" /> Graph</Button></Link>
            {f.classification !== 'documented_coverage' && (
              view.action ? (
                <Link to={`/p/${pid}/actions?action=${view.action.id}`}><Button size="sm" variant="primary">Corrective action ({view.action.status.replace('_', ' ')})</Button></Link>
              ) : (
                <Button size="sm" variant="primary" loading={draft.isPending} onClick={() => draft.mutate()}>
                  <ClipboardPlus className="h-4 w-4" /> Draft corrective action
                </Button>
              )
            )}
          </div>
        </div>
        <div className="space-y-4 px-4 py-3">
          <ErrorNote error={draft.error} />
          <section className="rounded-lg border border-border bg-surface-2/60 px-3 py-2.5">
            <h3 className="mb-2 font-mono text-[10px] font-medium uppercase tracking-widest text-muted">Control documentation checklist</h3>
            <ChecklistLamps checks={coverageChecks(f)} labels />
          </section>
          <section>
            <h3 className="mb-1 flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted">Why this needs attention <ProvenanceTag p={f.explanation_provenance} /></h3>
            <p className="text-sm leading-relaxed">{f.explanation}</p>
          </section>
          <section>
            <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Suggested next action</h3>
            <p className="text-sm">{f.next_action}</p>
          </section>
          <section>
            <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-muted">Deterministic checks</h3>
            <IssueList issues={f.issues} />
          </section>
          {f.uncertainty.length > 0 && (
            <section className="rounded-md border border-warn/30 bg-warn-bg/60 px-3 py-2">
              <h3 className="mb-1 text-xs font-semibold text-warn">Uncertainty</h3>
              <ul className="list-disc pl-4 text-sm text-warn">{f.uncertainty.map((u, i) => <li key={i}>{u}</li>)}</ul>
            </section>
          )}
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader title="FMEA evidence" actions={fmea && <SourceLink projectId={pid} src={fmea.source} />} />
          <div className="space-y-3 p-4">
            {fmea ? <RecordFields record={fmea} fields={FM_FIELDS} /> : <p className="text-sm text-muted">Record unavailable</p>}
            {fmea?.source.text && <EvidenceQuote label="Source row (verbatim)">{fmea.source.text}</EvidenceQuote>}
          </div>
        </Card>
        <Card>
          <CardHeader title={primary ? 'Governing control-plan item' : 'Control-plan evidence'} actions={primary && <SourceLink projectId={pid} src={primary.source} />} />
          <div className="space-y-3 p-4">
            {primary ? (
              <>
                <RecordFields record={primary} fields={CP_FIELDS} highlight={missingFields} />
                {primary.source.text && <EvidenceQuote label="Source row (verbatim)">{primary.source.text}</EvidenceQuote>}
              </>
            ) : (
              <p className="text-sm text-muted">No control-plan item could be related to this failure mode. {unrelated.length > 0 && `${unrelated.length} candidate item(s) were examined and judged unrelated.`}</p>
            )}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader title="Risk-to-control relationships" description="Relation judged semantically; adequacy decided by deterministic documentation checks" />
        {!f.links.length ? <Empty title="No candidate controls found" /> : (
          <ul className="divide-y divide-border">
            {[...related, ...unrelated].map(l => {
              const c = controls[l.control_id]
              return (
                <li key={l.control_id} className={cn('px-4 py-3', l.relation === 'unrelated' && 'opacity-60')}>
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <span className="font-mono text-xs text-muted">{c?.record_id ?? '—'}</span>
                    <span className="font-medium">{c?.characteristic ?? c?.control_method}</span>
                    <Badge tone={l.relation === 'addresses' ? 'ok' : l.relation === 'partially_addresses' ? 'warn' : 'neutral'}>{l.relation.replace('_', ' ')}</Badge>
                    {l.control_type !== 'unknown' && <Badge>{l.control_type}</Badge>}
                    {l.control_id === f.primary_control_id && <Badge tone="brand">governing</Badge>}
                    <ProvenanceTag p={l.judged_by} />
                    {l.evidence_verified ? <Badge tone="ok"><CheckCircle2 className="h-3 w-3" /> citation verified</Badge> : <Badge tone="bad">citation unverified</Badge>}
                  </div>
                  {l.rationale && <p className="mt-1 text-sm text-muted">{l.rationale}</p>}
                  {l.relation !== 'unrelated' && l.judged_by.provider === 'gemini' && (
                    <div className="mt-2 grid gap-2 md:grid-cols-2">
                      <EvidenceQuote label="Cited FMEA text">{l.fmea_quote}</EvidenceQuote>
                      <EvidenceQuote label="Cited control text">{l.control_quote}</EvidenceQuote>
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </Card>

      <Card>
        <CardHeader title="Engineer review" description={f.reviewed_at ? `Last updated ${fmtDate(f.reviewed_at)}` : 'Findings are advisory until reviewed by a qualified engineer'} />
        <div className="space-y-3 p-4">
          <Textarea placeholder="Review note (optional)" value={note} onChange={e => setNote(e.target.value)} aria-label="Review note" />
          <div className="flex flex-wrap gap-2">
            <Button variant="success" size="sm" loading={review.isPending && review.variables === 'confirmed'} onClick={() => review.mutate('confirmed')}><CheckCircle2 className="h-4 w-4" /> Confirm finding</Button>
            <Button size="sm" loading={review.isPending && review.variables === 'needs_info'} onClick={() => review.mutate('needs_info')}><HelpCircle className="h-4 w-4" /> Needs more information</Button>
            <Button size="sm" variant="ghost" loading={review.isPending && review.variables === 'dismissed'} onClick={() => review.mutate('dismissed')}><XCircle className="h-4 w-4" /> Dismiss</Button>
          </div>
          <ErrorNote error={review.error} />
          <Disclaimer>Foundry assesses documentation coverage only. It does not certify process capability, product safety or the physical effectiveness of any control.</Disclaimer>
        </div>
      </Card>
    </div>
  )
}

export default function AuditPage() {
  const pid = useProjectId()
  const [params, setParams] = useSearchParams()
  const audits = useAudits(pid)
  const runs = audits.data?.filter(r => r.status === 'completed') ?? []
  const runId = params.get('run') ?? runs[0]?.id
  const run = runs.find(r => r.id === runId)
  const findings = useFindings(pid, runId)
  const initialClass = params.get('class') as CoverageClass | null
  const [filter, setFilter] = useState<CoverageClass | 'gaps' | 'all'>(initialClass && initialClass in CLASS_META ? initialClass : 'all')
  const [query, setQuery] = useState('')
  const [highOnly, setHighOnly] = useState(false)

  const list = useMemo(() => (findings.data ?? []).filter(v => {
    const c = v.finding.classification
    if (filter === 'gaps' && c === 'documented_coverage') return false
    if (filter !== 'all' && filter !== 'gaps' && c !== filter) return false
    if (highOnly && !v.finding.risk.high_priority) return false
    if (query) {
      const hay = [v.finding.fmea_key, v.fmea?.failure_mode, v.fmea?.potential_cause, v.fmea?.process_step, v.finding.component_id].join(' ').toLowerCase()
      if (!hay.includes(query.toLowerCase())) return false
    }
    return true
  }), [findings.data, filter, query, highOnly])

  const selectedId = params.get('finding') ?? list[0]?.finding.id
  const selected = findings.data?.find(v => v.finding.id === selectedId)
  const select = (id: string) => { const p = new URLSearchParams(params); p.set('finding', id); setParams(p, { replace: true }) }

  if (audits.isLoading) return <Spinner />
  if (!runs.length) {
    return (
      <div className="mx-auto max-w-5xl">
        <PageHeader eyebrow="OP30 · Inspection bay" title="Risk audit" />
        <Card><Empty icon={<ShieldAlert className="h-8 w-8" />} title="No audit run yet">
          Upload an FMEA and a control plan in the <Link className="text-brand underline" to={`/p/${pid}/documents`}>document workspace</Link> and run the audit.
        </Empty></Card>
      </div>
    )
  }
  const counts = Object.fromEntries(CLASSES.map(c => [c, findings.data?.filter(v => v.finding.classification === c).length ?? 0]))

  return (
    <div className="mx-auto max-w-[96rem]">
      <PageHeader
        eyebrow="OP30 · Inspection bay"
        title="Risk audit"
        description="Every failure mode is matched to control-plan items and checked for documented method, acceptance criteria, frequency and reaction plan."
        actions={
          <Select className="w-full max-w-md sm:w-auto" value={runId} aria-label="Audit run"
            onChange={e => { const p = new URLSearchParams(); p.set('run', e.target.value); setParams(p) }}>
            {runs.map(r => (
              <option key={r.id} value={r.id}>
                {fmtDate(r.created_at)} · {r.mode}{r.baseline_run_id ? ' · revalidation' : ''} · {r.provenance.provider}
              </option>
            ))}
          </Select>
        }
      />
      {run && (
        <div className="mb-4 flex flex-wrap items-center gap-2 text-xs text-muted">
          <ProvenanceTag p={run.provenance} prefix="Relation judge:" />
          <Badge>{run.duration_ms} ms</Badge>
          <Badge>{run.llm_calls} Gemini calls</Badge>
          {run.baseline_run_id && <Link to={`/p/${pid}/actions?tab=revalidation&run=${run.id}`} className="text-brand hover:underline">View before/after comparison →</Link>}
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-[24rem_1fr]">
        <Card className="self-start lg:sticky lg:top-0">
          <div className="space-y-2 border-b border-border p-3">
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-subtle" aria-hidden />
              <Input className="pl-8" placeholder="Search failure modes, causes, steps…" value={query} onChange={e => setQuery(e.target.value)} aria-label="Search findings" />
            </div>
            <div className="flex flex-wrap gap-1" role="group" aria-label="Filter by classification">
              {(['all', 'gaps', ...CLASSES] as const).map(c => (
                <button key={c} onClick={() => setFilter(c)}
                  className={cn('inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs', filter === c ? 'border-brand bg-brand/10 text-brand' : 'border-border text-muted hover:text-text')}>
                  {c !== 'all' && c !== 'gaps' && <ClassLamp value={c} size={6} />}{' '}
                  {c === 'all' ? `All (${findings.data?.length ?? 0})` : c === 'gaps' ? 'All gaps' : `${CLASS_META[c].short} (${counts[c]})`}
                </button>
              ))}
            </div>
            <label className="flex items-center gap-2 text-xs text-muted">
              <input type="checkbox" checked={highOnly} onChange={e => setHighOnly(e.target.checked)} /> High documented risk only
            </label>
          </div>
          {findings.isLoading ? <Spinner /> : !list.length ? <Empty title="No findings match the filters" /> : (
            <ul className="max-h-[70vh] overflow-auto py-1">
              {list.map(v => {
                const f = v.finding
                return (
                  <li key={f.id} className="px-2 py-1">
                    {/* Inspection tag: colour notch + punched hole, as on a physical quality tag */}
                    <button onClick={() => select(f.id)}
                      className={cn('relative w-full overflow-hidden rounded-lg border py-2.5 pl-7 pr-3 text-left transition-all',
                        f.id === selectedId ? 'border-brand/60 bg-brand/8 shadow-[0_0_0_1px_var(--glow)]' : 'border-border bg-surface-2/50 hover:border-subtle')}>
                      <span className="absolute inset-y-0 left-0 w-1.5" style={{ background: CLASS_META[f.classification].color }} aria-hidden />
                      <span className="absolute left-3 top-3 h-2 w-2 rounded-full border border-border bg-bg" aria-hidden />
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-[11px] font-semibold">{f.fmea_key}</span>
                        <ClassBadge value={f.classification} short />
                        {f.risk.high_priority && <Badge tone="bad">High</Badge>}
                        {f.review_status !== 'unreviewed' && <CheckCircle2 className="h-3.5 w-3.5 text-ok" aria-label="Reviewed" />}
                        <span className="ml-auto font-mono text-[10px] tabular-nums text-subtle" title="Priority score">P{Math.round(f.priority_score)}</span>
                      </div>
                      <div className="mt-1 line-clamp-2 text-sm">{v.fmea?.failure_mode}</div>
                      <div className="mt-1.5 flex items-center justify-between gap-2">
                        <span className="truncate font-mono text-[10px] text-muted">{v.fmea?.process_step?.match(/^OP\s*\d+/i)?.[0] ?? '—'} · {f.component_id ?? 'no component'}</span>
                        <ChecklistLamps checks={coverageChecks(f)} />
                      </div>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </Card>
        <div className="min-w-0">
          <ErrorNote error={findings.error} />
          {selected ? <FindingDetail key={selected.finding.id} pid={pid} view={selected} /> : <Card><Empty title="Select a finding" /></Card>}
        </div>
      </div>
    </div>
  )
}
