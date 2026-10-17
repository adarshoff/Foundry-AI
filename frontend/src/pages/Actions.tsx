import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, CheckCircle2, ClipboardCheck, HelpCircle, RefreshCw, Upload, XCircle } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ClassBadge, Disclaimer, ProvenanceTag } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, PageHeader, Select, Spinner, Stat, Textarea } from '@/components/ui'
import { api } from '@/lib/api'
import { useAudits, useProjectId } from '@/lib/hooks'
import type { CorrectiveAction, CorrectiveActionDraft, FindingComparison, RevalidationReport } from '@/lib/types'
import { cn, fieldLabel, fmtDate } from '@/lib/utils'

const STATUS_TONE = { draft: 'neutral', approved: 'ok', rejected: 'bad', clarification_requested: 'warn' } as const

function ActionEditor({ pid, action }: { pid: string; action: CorrectiveAction }) {
  const qc = useQueryClient()
  const [draft, setDraft] = useState<CorrectiveActionDraft>(action.current)
  const [comment, setComment] = useState('')
  const [showOriginal, setShowOriginal] = useState(false)
  useEffect(() => setDraft(action.current), [action])
  const locked = action.status === 'approved'
  const dirty = JSON.stringify(draft) !== JSON.stringify(action.current)
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['actions', pid] })
    qc.invalidateQueries({ queryKey: ['summary', pid] })
    qc.invalidateQueries({ queryKey: ['findings', pid] })
  }
  const save = useMutation({ mutationFn: () => api.editAction(pid, action.id, draft), onSuccess: refresh })
  const decide = useMutation({
    mutationFn: (d: 'approve' | 'reject' | 'clarify') => api.decideAction(pid, action.id, d, comment || undefined),
    onSuccess: () => { setComment(''); refresh() },
  })
  const text = (key: 'identified_issue' | 'potential_impact' | 'proposed_improvement', label: string, rows = 3) => (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-muted">{label}</span>
      <Textarea rows={rows} value={draft[key]} disabled={locked} onChange={e => setDraft({ ...draft, [key]: e.target.value })} />
    </label>
  )
  const list = (key: 'supporting_evidence' | 'requires_engineering_confirmation', label: string) => (
    <label className="block">
      <span className="mb-1 block text-xs font-medium text-muted">{label} <span className="text-subtle">(one per line)</span></span>
      <Textarea rows={3} value={draft[key].join('\n')} disabled={locked}
        onChange={e => setDraft({ ...draft, [key]: e.target.value.split('\n') })}
        onBlur={() => setDraft(d => ({ ...d, [key]: d[key].map(s => s.trim()).filter(Boolean) }))} />
    </label>
  )

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title={<span className="flex items-center gap-2">Corrective action · <span className="font-mono">{action.fmea_key}</span> <Badge tone={STATUS_TONE[action.status]}>{action.status.replace('_', ' ')}</Badge></span>}
          description={`Created ${fmtDate(action.created_at)} · advisory until approved by an authorised engineer`}
          actions={<>
            <ProvenanceTag p={action.provenance} prefix="Draft:" />
            <Link to={`/p/${pid}/audit?run=${action.run_id}&finding=${action.finding_id}`} className="text-xs text-brand hover:underline">Open finding</Link>
          </>}
        />
        <div className="space-y-3 p-4">
          {!action.validation.passed || action.validation.notes.length ? (
            <div className={cn('rounded-md border px-3 py-2 text-sm', action.validation.passed ? 'border-border bg-surface-2' : 'border-bad/40 bg-bad-bg text-bad')}>
              <div className="font-medium">{action.validation.passed ? 'Validation notes' : 'Validation failed — review before approving'}</div>
              <ul className="mt-1 list-disc pl-5">
                {action.validation.notes.map((n, i) => <li key={i}>{n}</li>)}
                {action.validation.unsupported_values.length > 0 && <li>Values not found in source documents: {action.validation.unsupported_values.join(', ')}</li>}
              </ul>
            </div>
          ) : (
            <p className="flex items-center gap-1.5 text-sm text-ok"><CheckCircle2 className="h-4 w-4" /> Draft passed validation: no unsupported values or invalid references.</p>
          )}
          {text('identified_issue', 'Identified issue')}
          {list('supporting_evidence', 'Supporting evidence')}
          {text('potential_impact', 'Potential impact', 2)}
          {text('proposed_improvement', 'Proposed documentation / inspection improvement')}
          {list('requires_engineering_confirmation', 'Information requiring engineering confirmation')}
          <div className="flex flex-wrap items-center gap-2">
            {!locked && <Button onClick={() => save.mutate()} disabled={!dirty} loading={save.isPending}>Save edits</Button>}
            <button className="text-xs text-muted hover:text-text" onClick={() => setShowOriginal(s => !s)}>{showOriginal ? 'Hide' : 'Show'} original AI draft</button>
          </div>
          {showOriginal && (
            <pre className="max-h-64 overflow-auto rounded-md bg-surface-2 p-3 text-xs whitespace-pre-wrap">{JSON.stringify(action.ai_draft, null, 2)}</pre>
          )}
          <ErrorNote error={save.error} />
        </div>
      </Card>

      {!locked && (
        <Card>
          <CardHeader title="Engineer decision" description="Rejecting or requesting clarification requires a comment" />
          <div className="space-y-3 p-4">
            <Textarea placeholder="Comment" value={comment} onChange={e => setComment(e.target.value)} aria-label="Decision comment" />
            <div className="flex flex-wrap gap-2">
              <Button variant="success" disabled={dirty} title={dirty ? 'Save edits first' : undefined} loading={decide.isPending && decide.variables === 'approve'} onClick={() => decide.mutate('approve')}><CheckCircle2 className="h-4 w-4" /> Approve</Button>
              <Button loading={decide.isPending && decide.variables === 'clarify'} onClick={() => decide.mutate('clarify')}><HelpCircle className="h-4 w-4" /> Request clarification</Button>
              <Button variant="danger" loading={decide.isPending && decide.variables === 'reject'} onClick={() => decide.mutate('reject')}><XCircle className="h-4 w-4" /> Reject</Button>
            </div>
            <ErrorNote error={decide.error} />
          </div>
        </Card>
      )}

      <Card>
        <CardHeader title="Approval history" />
        <ol className="space-y-3 p-4">
          {action.history.map((h, i) => (
            <li key={i} className="flex gap-3 text-sm">
              <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-brand" />
              <div>
                <div><b className="capitalize">{h.action.replace('_', ' ')}</b> · {h.actor} · <span className="text-muted">{fmtDate(h.timestamp)}</span></div>
                {h.comment && <div className="text-muted">{h.comment}</div>}
              </div>
            </li>
          ))}
        </ol>
      </Card>
    </div>
  )
}

function ComparisonRow({ c }: { c: FindingComparison }) {
  const [open, setOpen] = useState(c.status === 'resolved' || c.status === 'improved')
  const tone = { resolved: 'ok', improved: 'ok', unchanged: 'neutral', regressed: 'bad', new: 'info', removed: 'neutral' }[c.status] as 'ok'
  const fields = ['characteristic', 'control_method', 'acceptance_criteria', 'frequency', 'reaction_plan']
  return (
    <li className="px-4 py-3">
      <button className="flex w-full flex-wrap items-center gap-2 text-left" onClick={() => setOpen(o => !o)} aria-expanded={open}>
        <span className="font-mono text-xs text-muted">{c.fmea_key}</span>
        <span className="min-w-0 flex-1 truncate text-sm font-medium">{c.failure_mode}</span>
        <ClassBadge value={c.before_class} short /> <ArrowRight className="h-3.5 w-3.5 text-muted" /> <ClassBadge value={c.after_class} short />
        <Badge tone={tone} className="capitalize">{c.status}</Badge>
        {c.corrective_action_status && <Badge>CA: {c.corrective_action_status.replace('_', ' ')}</Badge>}
      </button>
      {open && (
        <div className="mt-3 space-y-3">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-muted">
                <tr><th className="w-40 py-1 pr-3 font-medium">Field</th><th className="py-1 pr-3 font-medium">Original control ({c.before_control?.record_id ?? 'none'})</th><th className="py-1 font-medium">Revised control ({c.after_control?.record_id ?? 'none'})</th></tr>
              </thead>
              <tbody className="divide-y divide-border">
                {fields.map(f => {
                  const b = c.before_control?.[f]
                  const a = c.after_control?.[f]
                  const isNew = f in c.newly_documented
                  return (
                    <tr key={f} className="align-top">
                      <td className="py-1.5 pr-3 text-xs text-muted">{fieldLabel(f)}</td>
                      <td className={cn('py-1.5 pr-3', !b && 'italic text-subtle')}>{b ?? 'Not documented'}</td>
                      <td className={cn('py-1.5', !a && 'italic text-subtle', isNew && 'rounded bg-ok-bg px-1.5 text-ok')}>{a ?? 'Not documented'}{isNew && <Badge tone="ok" className="ml-2">newly documented</Badge>}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <div className="grid gap-3 md:grid-cols-3">
            <IssueGroup title="Resolved" tone="ok" issues={c.resolved_issues.map(i => i.message)} />
            <IssueGroup title="Remaining gaps" tone="warn" issues={c.remaining_issues.map(i => i.message)} />
            <IssueGroup title="New issues" tone="bad" issues={c.new_issues.map(i => i.message)} />
          </div>
          <div className="text-xs text-muted">Finding review status after revalidation: {c.review_status?.replace('_', ' ') ?? '—'}</div>
        </div>
      )}
    </li>
  )
}

function IssueGroup({ title, tone, issues }: { title: string; tone: 'ok' | 'warn' | 'bad'; issues: string[] }) {
  return (
    <div className="rounded-md border border-border p-2.5">
      <div className="mb-1 flex items-center gap-2 text-xs font-semibold text-muted">{title} <Badge tone={issues.length ? tone : 'neutral'}>{issues.length}</Badge></div>
      {issues.length ? <ul className="list-disc space-y-0.5 pl-4 text-xs">{issues.map((m, i) => <li key={i}>{m}</li>)}</ul> : <p className="text-xs text-subtle">None</p>}
    </div>
  )
}

function ReportView({ report }: { report: RevalidationReport }) {
  const changed = report.record_changes.filter(r => r.change !== 'unchanged')
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Documented coverage before" value={`${report.coverage_before_pct}%`} />
        <Stat label="Documented coverage after" value={`${report.coverage_after_pct}%`} tone="ok" />
        <Stat label="Findings resolved" value={report.comparisons.filter(c => c.status === 'resolved').length} tone="ok" />
        <Stat label="Remaining gaps" value={report.comparisons.filter(c => c.after_class && c.after_class !== 'documented_coverage').length} tone="warn" />
      </div>
      <Card>
        <CardHeader title="Before and after, per failure mode" description={report.disclaimer} />
        <ul className="divide-y divide-border">{report.comparisons.map(c => <ComparisonRow key={c.fmea_key} c={c} />)}</ul>
      </Card>
      <Card>
        <CardHeader title="Control-plan revision changes" description={`${changed.length} of ${report.record_changes.length} items changed`} />
        <ul className="divide-y divide-border">
          {changed.map(r => (
            <li key={r.key} className="flex flex-wrap items-center gap-2 px-4 py-2 text-sm">
              <span className="font-mono text-xs">{r.key}</span>
              <Badge tone={r.change === 'added' ? 'ok' : r.change === 'removed' ? 'bad' : 'info'}>{r.change}</Badge>
              <span className="text-muted">{r.change === 'modified' ? r.fields_changed.map(fieldLabel).join(', ') : (r.after ?? r.before)?.characteristic}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  )
}

function Revalidation({ pid }: { pid: string }) {
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const audits = useAudits(pid)
  const docs = useQuery({ queryKey: ['documents', pid], queryFn: () => api.documents(pid) })
  const project = useQuery({ queryKey: ['project', pid], queryFn: () => api.project(pid) })
  const baselines = audits.data?.filter(r => r.status === 'completed' && !r.baseline_run_id) ?? []
  const [baselineId, setBaselineId] = useState('')
  const baseline = baselines.find(b => b.id === baselineId) ?? baselines[0]
  const revisions = (docs.data ?? []).filter(d => d.kind === 'control_plan' && d.status === 'extracted' && d.id !== baseline?.control_plan_document_id)
  const [revisedId, setRevisedId] = useState('')
  const revised = revisedId || revisions[revisions.length - 1]?.id || ''
  const shownRun = params.get('run')

  const comparison = useQuery({
    queryKey: ['comparison', pid, shownRun], queryFn: () => api.comparison(pid, shownRun!), enabled: !!shownRun,
  })
  const onDone = (runId: string) => {
    qc.invalidateQueries({ queryKey: ['audits', pid] })
    qc.invalidateQueries({ queryKey: ['summary', pid] })
    qc.invalidateQueries({ queryKey: ['actions', pid] })
    setParams({ tab: 'revalidation', run: runId })
  }
  const run = useMutation({ mutationFn: () => api.revalidate(pid, baseline!.id, revised), onSuccess: r => onDone(r.run.id) })
  const refreshDocs = () => qc.invalidateQueries({ queryKey: ['documents', pid] })
  const upload = useMutation({
    mutationFn: (file: File) => api.upload(pid, file, 'control_plan', baseline?.control_plan_document_id),
    onSuccess: d => { setRevisedId(d.id); refreshDocs() },
  })
  const sample = useMutation({
    mutationFn: () => api.uploadRegistryRevision(pid, baseline!.control_plan_document_id),
    onSuccess: d => { setRevisedId(d.id); refreshDocs() },
  })

  if (audits.isLoading || docs.isLoading) return <Spinner />
  if (!baseline) return <Card><Empty title="Run an audit first">Revalidation compares a baseline audit against a re-audit on the revised control plan.</Empty></Card>

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Revalidate corrective actions" description="Upload the revised control plan, re-run the same audit against the same FMEA, and compare documentation coverage." />
        <div className="grid gap-3 p-4 md:grid-cols-2">
          <label className="text-xs text-muted">Baseline audit
            <Select className="mt-1" value={baseline.id} onChange={e => setBaselineId(e.target.value)}>
              {baselines.map(b => <option key={b.id} value={b.id}>{fmtDate(b.created_at)} · {b.mode} · {b.counts.documented_coverage}/{b.counts.total} documented</option>)}
            </Select>
          </label>
          <label className="text-xs text-muted">Revised control plan
            <Select className="mt-1" value={revised} onChange={e => setRevisedId(e.target.value)}>
              {!revisions.length && <option value="">Upload a revision first</option>}
              {revisions.map(d => <option key={d.id} value={d.id}>{d.filename} (r{d.revision})</option>)}
            </Select>
          </label>
          <div className="flex flex-wrap items-center gap-2 md:col-span-2">
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-md border border-border bg-surface-2 px-3 py-1.5 text-sm">
              <Upload className="h-4 w-4" /> {upload.isPending ? 'Uploading…' : 'Upload revised control plan'}
              <input type="file" accept=".pdf,.xlsx,.xlsm" className="sr-only" onChange={e => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
            </label>
            {project.data && project.data.kind !== 'user' && (
              <Button loading={sample.isPending} onClick={() => sample.mutate()}>Use the bundled revised control plan</Button>
            )}
            <Button variant="primary" disabled={!revised} loading={run.isPending} onClick={() => run.mutate()}>
              <RefreshCw className="h-4 w-4" /> Re-audit & compare
            </Button>
          </div>
          <div className="md:col-span-2 space-y-2 empty:hidden">
            <ErrorNote error={upload.error ?? sample.error ?? run.error} />
          </div>
          <Disclaimer>Revalidation verifies that the documentation now contains the previously missing information. It does not verify the physical effectiveness of the manufacturing process.</Disclaimer>
        </div>
      </Card>
      {shownRun && (comparison.isLoading ? <Spinner label="Loading comparison…" /> : comparison.error ? <ErrorNote error={comparison.error} /> : comparison.data && <ReportView report={comparison.data} />)}
    </div>
  )
}

export default function ActionsPage() {
  const pid = useProjectId()
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'revalidation' ? 'revalidation' : 'actions'
  const { data, isLoading, error } = useQuery({ queryKey: ['actions', pid], queryFn: () => api.actions(pid) })
  const selectedId = params.get('action') ?? data?.[0]?.id
  const selected = useMemo(() => data?.find(a => a.id === selectedId), [data, selectedId])

  return (
    <div className="mx-auto max-w-7xl">
      <PageHeader eyebrow="OP60 · Rework"
        title="Corrective-action workspace" description="Review, edit, approve or reject AI-drafted documentation improvements, then revalidate them against the revised control plan." />
      <div className="mb-4 flex gap-1 border-b border-border" role="tablist">
        {(['actions', 'revalidation'] as const).map(t => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setParams({ tab: t })}
            className={cn('-mb-px border-b-2 px-3 py-2 text-sm', tab === t ? 'border-brand font-medium text-brand' : 'border-transparent text-muted hover:text-text')}>
            {t === 'actions' ? `Corrective actions (${data?.length ?? 0})` : 'Revalidation'}
          </button>
        ))}
      </div>
      {tab === 'revalidation' ? <Revalidation pid={pid} /> : isLoading ? <Spinner /> : error ? <ErrorNote error={error} /> : !data?.length ? (
        <Card><Empty icon={<ClipboardCheck className="h-8 w-8" />} title="No corrective actions yet">
          Open a finding in the <Link className="text-brand underline" to={`/p/${pid}/audit?filter=gaps`}>risk audit</Link> and choose “Draft corrective action”.
        </Empty></Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
          <Card className="self-start">
            <ul className="divide-y divide-border">
              {data.map(a => (
                <li key={a.id}>
                  <button onClick={() => setParams({ action: a.id })} className={cn('w-full px-3 py-2.5 text-left hover:bg-surface-2', a.id === selected?.id && 'bg-brand/10')}>
                    <div className="flex items-center gap-2"><span className="font-mono text-xs">{a.fmea_key}</span><Badge tone={STATUS_TONE[a.status]}>{a.status.replace('_', ' ')}</Badge></div>
                    <div className="mt-1 line-clamp-2 text-xs text-muted">{a.current.proposed_improvement}</div>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          {selected && <ActionEditor key={selected.id} pid={pid} action={selected} />}
        </div>
      )}
    </div>
  )
}
