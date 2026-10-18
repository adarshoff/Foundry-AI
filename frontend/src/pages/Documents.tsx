import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Camera, CheckCircle2, Columns3, FileSpreadsheet, FileText, Pencil, Play, Upload, XCircle } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AgentPanel } from '@/components/AgentPanel'
import { ProvenanceTag, SourceLink } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Input, PageHeader, Select, Spinner } from '@/components/ui'
import { api } from '@/lib/api'
import { useProjectId, useStatus } from '@/lib/hooks'
import type { AnyRecord, AuditMode, ColumnMapping, DocumentInfo, DocumentKind, VisualAssessment } from '@/lib/types'
import { cn, fieldLabel, fmtDate, groupPageMessages } from '@/lib/utils'

const FMEA_COLS = ['record_id', 'process_step', 'component_id', 'failure_mode', 'potential_cause', 'severity', 'occurrence', 'detection', 'prevention_controls', 'detection_controls']
const CP_COLS = ['record_id', 'process_step', 'component_id', 'characteristic', 'control_method', 'inspection_type', 'acceptance_criteria', 'frequency', 'reaction_plan', 'responsible_role']

const STATUS_TONE: Record<DocumentInfo['status'], 'ok' | 'bad' | 'warn' | 'info'> = {
  extracted: 'ok', failed: 'bad', mapping_review: 'warn', processing: 'info', uploaded: 'info',
}
const STATUS_LABEL: Record<DocumentInfo['status'], string> = {
  extracted: 'extracted', failed: 'failed', mapping_review: 'mapping review', processing: 'processing…', uploaded: 'uploaded',
}

/** Live progress of the document's processing job (polls while it runs). */
function JobProgress({ pid, jobId }: { pid: string; jobId: string }) {
  const qc = useQueryClient()
  const { data } = useQuery({
    queryKey: ['job', pid, jobId], queryFn: () => api.job(pid, jobId),
    refetchInterval: q => (q.state.data && ['succeeded', 'failed'].includes(q.state.data.status) ? false : 1000),
  })
  const done = !!data && ['succeeded', 'failed'].includes(data.status)
  useEffect(() => { if (done) qc.invalidateQueries({ queryKey: ['documents', pid] }) }, [done, pid, qc])
  if (done) return null
  return (
    <div className="flex items-center gap-3 border-b border-border bg-info-bg/40 px-4 py-2 text-xs text-info" role="status">
      <span>{data?.stage || 'Queued'}</span>
      <div className="h-1.5 w-40 overflow-hidden rounded-full bg-surface-2">
        <div className="h-full bg-info transition-all" style={{ width: `${Math.round((data?.progress ?? 0) * 100)}%` }} />
      </div>
    </div>
  )
}

const METHOD_LABEL: Record<ColumnMapping['method'], string> = {
  rules: 'terminology rules', template_memory: 'template memory', gemini: 'Gemini', engineer: 'engineer', none: '—',
}

/** Engineer review of how each source column is interpreted. Confirming re-extracts from the stored file. */
function MappingReview({ pid, doc }: { pid: string; doc: DocumentInfo }) {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['mapping', pid, doc.id, doc.job_id], queryFn: () => api.schemaMapping(pid, doc.id) })
  const [open, setOpen] = useState(doc.status === 'mapping_review')
  const [choices, setChoices] = useState<Record<string, string>>({})
  const [remember, setRemember] = useState(true)
  const save = useMutation({
    mutationFn: () => api.reviewMapping(pid, doc.id, Object.entries(choices).map(([k, f]) => {
      const [table, column] = k.split('#')
      return { table, column: Number(column), field: f || null }
    }), remember),
    onSuccess: () => {
      setChoices({})
      qc.invalidateQueries({ queryKey: ['documents', pid] })
      qc.invalidateQueries({ queryKey: ['records', pid, doc.id] })
      qc.invalidateQueries({ queryKey: ['visual', pid] })
    },
  })
  if (!data || !data.columns.length) return null
  const pending = data.columns.filter(c => c.status === 'needs_review').length
  return (
    <div className={cn('border-b border-border', doc.status === 'mapping_review' && 'bg-warn-bg/30')}>
      <button className="flex w-full items-center gap-2 px-4 py-2 text-left text-xs" onClick={() => setOpen(o => !o)}>
        <Columns3 className="h-3.5 w-3.5 text-muted" />
        <span className="font-medium">Column interpretation</span>
        <span className="text-muted">
          {data.columns.length} columns{pending ? ` · ${pending} need review` : ''}{data.confirmed_by ? ` · confirmed by ${data.confirmed_by}` : ''}
        </span>
        {pending > 0 && <Badge tone="warn">review required</Badge>}
        <span className="ml-auto text-muted">{open ? 'Hide' : 'Show'}</span>
      </button>
      {open && (
        <div className="px-4 pb-3">
          {data.review_reasons.length > 0 && (
            <ul className="mb-2 space-y-0.5 text-xs text-warn">
              {groupPageMessages(data.review_reasons).map((r, i) => <li key={i} className="flex gap-1.5"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{r}</li>)}
            </ul>
          )}
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-left text-muted">
                <tr>
                  <th className="py-1 pr-3 font-medium">Source column</th>
                  <th className="py-1 pr-3 font-medium">Sample values (evidence)</th>
                  <th className="py-1 pr-3 font-medium">Interpreted as</th>
                  <th className="py-1 pr-3 font-medium">By</th>
                  <th className="py-1 font-medium">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {data.columns.map(c => {
                  const key = `${c.table}#${c.column}`
                  const applied = c.status === 'accepted' || c.status === 'confirmed' ? (c.field ?? '') : ''
                  const value = key in choices ? choices[key] : applied
                  return (
                    <tr key={key} className="align-top">
                      <td className="py-1.5 pr-3">
                        <span className="font-medium">{c.header || `column ${c.column + 1}`}</span>
                        <div className="text-[10px] text-subtle">{c.table}</div>
                      </td>
                      <td className="max-w-72 py-1.5 pr-3 text-muted">{c.samples.length ? c.samples.join(' · ') : <i className="text-subtle">empty</i>}</td>
                      <td className="py-1.5 pr-3">
                        <Select className="h-7 min-w-44 text-xs" value={value} aria-label={`Field for ${c.header || `column ${c.column + 1}`}`}
                          onChange={e => setChoices(ch => ({ ...ch, [key]: e.target.value }))}>
                          <option value="">— not extracted —</option>
                          {data.allowed_fields.map(f => <option key={f} value={f}>{fieldLabel(f)}</option>)}
                        </Select>
                        {c.status === 'needs_review' && c.field && <div className="mt-0.5 text-[10px] text-warn">proposed: {fieldLabel(c.field)}</div>}
                      </td>
                      <td className="py-1.5 pr-3 whitespace-nowrap text-muted" title={c.reason}>
                        {METHOD_LABEL[c.method]}{c.method === 'gemini' ? ` (${c.confidence.toFixed(2)})` : ''}
                      </td>
                      <td className="py-1.5">
                        <Badge tone={c.status === 'needs_review' ? 'warn' : c.status === 'ignored' ? undefined : 'ok'} title={c.reason}>{c.status.replace('_', ' ')}</Badge>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Button size="sm" variant="primary" loading={save.isPending} onClick={() => save.mutate()}>Confirm mapping &amp; re-extract</Button>
            <label className="flex items-center gap-1.5 text-xs text-muted">
              <input type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)} /> Remember these headers for this project
            </label>
            <span className="text-[11px] text-subtle">Columns still awaiting review without a choice are not extracted. Record ids and manual corrections are preserved.</span>
          </div>
          <ErrorNote error={save.error} />
        </div>
      )}
    </div>
  )
}

const INSPECT_TONE = { yes: 'ok', no: undefined, uncertain: 'warn' } as const

/** Camera-inspectability proposals per failure mode; engineer approval is required before they are used. */
function VisualAssessments({ pid, docId }: { pid: string; docId: string }) {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['visual', pid], queryFn: () => api.visualAssessments(pid) })
  const review = useMutation({
    mutationFn: ({ a, decision }: { a: VisualAssessment; decision: 'approve' | 'reject' }) => api.reviewAssessment(pid, a.id, { decision }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['visual', pid] }); qc.invalidateQueries({ queryKey: ['summary', pid] }) },
  })
  const items = (data ?? []).filter(a => a.document_id === docId)
  if (!items.length) return null
  return (
    <div className="border-t border-border">
      <div className="flex flex-wrap items-center gap-2 px-4 py-2 text-xs">
        <Camera className="h-3.5 w-3.5 text-muted" /><span className="font-medium">Visual inspectability</span>
        <span className="text-muted">Which failure modes a camera could plausibly inspect. Used for defect specifications only after approval; actual detectability is measured by model evaluation.</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-surface-2 text-left text-muted">
            <tr>{['FM', 'Failure mode', 'Camera?', 'Category', 'Location (quoted)', 'Basis', 'By', 'Review'].map(h => <th key={h} className="px-3 py-1.5 font-medium">{h}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-border">
            {items.map(a => (
              <tr key={a.id} className="align-top">
                <td className="px-3 py-1.5 font-mono">{a.fmea_key}</td>
                <td className="max-w-60 px-3 py-1.5">{a.failure_mode}</td>
                <td className="px-3 py-1.5"><Badge tone={INSPECT_TONE[a.camera_inspectable]}>{a.camera_inspectable}</Badge></td>
                <td className="px-3 py-1.5">{a.defect_category ?? '—'}</td>
                <td className="max-w-48 px-3 py-1.5 text-muted">{a.location_text ? `“${a.location_text}”` : <i className="text-subtle">not stated</i>}</td>
                <td className="max-w-72 px-3 py-1.5 text-muted">{a.basis}</td>
                <td className="px-3 py-1.5"><ProvenanceTag p={a.provenance} /></td>
                <td className="px-3 py-1.5 whitespace-nowrap">
                  {a.status === 'proposed' ? (
                    <span className="flex gap-1">
                      <Button size="sm" onClick={() => review.mutate({ a, decision: 'approve' })} aria-label={`Approve ${a.fmea_key}`}><CheckCircle2 className="h-3.5 w-3.5" /></Button>
                      <Button size="sm" onClick={() => review.mutate({ a, decision: 'reject' })} aria-label={`Reject ${a.fmea_key}`}><XCircle className="h-3.5 w-3.5" /></Button>
                    </span>
                  ) : <Badge tone={a.status === 'approved' ? 'ok' : 'bad'}>{a.status} · {a.reviewed_by}</Badge>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}


function UploadPanel({ pid, docs }: { pid: string; docs: DocumentInfo[] }) {
  const qc = useQueryClient()
  const { data: status } = useStatus()
  const [kind, setKind] = useState<DocumentKind | 'auto'>('auto')
  const [revisionOf, setRevisionOf] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const upload = useMutation({
    // A .glb 3D model uploaded here goes to the digital twin; part mappings are proposed for engineer approval.
    mutationFn: () => (file!.name.toLowerCase().endsWith('.glb')
      ? api.uploadModel(pid, file!) : api.upload(pid, file!, kind, revisionOf || undefined)),
    onSuccess: () => {
      setFile(null)
      if (input.current) input.current.value = ''
      for (const k of ['documents', 'summary', 'model', 'mappings', 'components']) qc.invalidateQueries({ queryKey: [k, pid] })
    },
  })
  const sameKind = kind === 'auto' ? docs : docs.filter(d => d.kind === kind)
  return (
    <Card>
      <CardHeader title="Upload document" description={`FMEA and control plan as PDF or Excel (.xlsx, max ${status?.limits.max_upload_mb ?? 15} MB): the type is detected from the column headers. A 3D model (.glb) goes to the Digital Twin with proposed part mappings for your approval.`} />
      <form className="grid gap-3 p-4 sm:grid-cols-[10rem_1fr_12rem_auto]" onSubmit={e => { e.preventDefault(); if (file) upload.mutate() }}>
        <Select value={kind} onChange={e => { setKind(e.target.value as DocumentKind); setRevisionOf('') }} aria-label="Document type">
          <option value="auto">Auto-detect type</option>
          <option value="fmea">Process FMEA</option>
          <option value="control_plan">Control plan</option>
        </Select>
        <input
          ref={input} type="file" accept=".pdf,.xlsx,.xlsm,.glb" aria-label="File"
          onChange={e => setFile(e.target.files?.[0] ?? null)}
          className="block w-full text-sm text-muted file:mr-3 file:rounded-md file:border file:border-border file:bg-surface-2 file:px-3 file:py-1.5 file:text-sm file:text-text"
        />
        <Select value={revisionOf} onChange={e => setRevisionOf(e.target.value)} aria-label="Revision of">
          <option value="">New document</option>
          {sameKind.map(d => <option key={d.id} value={d.id}>Revision of {d.filename} (r{d.revision})</option>)}
        </Select>
        <Button type="submit" variant="primary" loading={upload.isPending} disabled={!file}>
          <Upload className="h-4 w-4" /> Upload & extract
        </Button>
      </form>
      <p className="px-4 pb-3 text-[11px] text-subtle">Any FMEA / control-plan table layout: columns are interpreted by terminology rules and this project's confirmed templates; columns they cannot resolve are interpreted by the Gemini schema-mapping agent when you run Agent analysis, and anything uncertain is sent to you for review. Processing runs in the background.</p>
      <div className="px-4 pb-4 empty:hidden"><ErrorNote error={upload.error} /></div>
    </Card>
  )
}

function RunAuditPanel({ pid, docs }: { pid: string; docs: DocumentInfo[] }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { data: status } = useStatus()
  const usable = (d: DocumentInfo) => d.status === 'extracted' || (d.status === 'mapping_review' && (d.extraction?.record_count ?? 0) > 0)
  const fmeas = docs.filter(d => d.kind === 'fmea' && usable(d))
  const cps = docs.filter(d => d.kind === 'control_plan' && usable(d))
  const tag = (d: DocumentInfo) => d.status === 'mapping_review' ? ' (mapping not reviewed)' : ''
  const [fmeaChoice, setFmea] = useState('')
  const [cpChoice, setCp] = useState('')
  const [mode, setMode] = useState<AuditMode>('hybrid')
  // Default to the most recent extracted document of each kind until the user chooses.
  const fmea = fmeaChoice || fmeas[fmeas.length - 1]?.id || ''
  const cp = cpChoice || cps[cps.length - 1]?.id || ''
  const run = useMutation({
    mutationFn: () => api.runAudit(pid, fmea, cp, mode),
    onSuccess: r => {
      qc.invalidateQueries({ queryKey: ['audits', pid] })
      qc.invalidateQueries({ queryKey: ['summary', pid] })
      navigate(`/p/${pid}/audit?run=${r.id}`)
    },
  })
  return (
    <Card>
      <CardHeader title="Baselines and direct audit" description="Keyword and LLM-only baselines for comparison with the agent workflow (the hybrid option runs the same deterministic checks without agents)." />
      <div className="grid gap-3 p-4 md:grid-cols-[1fr_1fr_14rem_auto]">
        <Select value={fmea} onChange={e => setFmea(e.target.value)} aria-label="FMEA document">
          {!fmeas.length && <option value="">No extracted FMEA</option>}
          {fmeas.map(d => <option key={d.id} value={d.id}>{d.filename} (r{d.revision}){tag(d)}</option>)}
        </Select>
        <Select value={cp} onChange={e => setCp(e.target.value)} aria-label="Control plan document">
          {!cps.length && <option value="">No extracted control plan</option>}
          {cps.map(d => <option key={d.id} value={d.id}>{d.filename} (r{d.revision}){tag(d)}</option>)}
        </Select>
        <Select value={mode} onChange={e => setMode(e.target.value as AuditMode)} aria-label="Audit mode">
          <option value="hybrid">Hybrid (rules only; Gemini runs in Agent analysis)</option>
          <option value="keyword_baseline">Keyword baseline</option>
          <option value="llm_only" disabled={status?.llm.provider !== 'gemini'}>LLM-only baseline (Gemini)</option>
        </Select>
        <Button variant="primary" onClick={() => run.mutate()} loading={run.isPending} disabled={!fmea || !cp}>
          <Play className="h-4 w-4" /> Run audit
        </Button>
      </div>
      <div className="px-4 pb-4 empty:hidden"><ErrorNote error={run.error} /></div>
    </Card>
  )
}

function EditableCell({ pid, record, field, docId }: { pid: string; record: AnyRecord; field: string; docId: string }) {
  const qc = useQueryClient()
  const value = (record as unknown as Record<string, unknown>)[field]
  const raw = record.raw_values?.[field]
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(value == null ? '' : String(value))
  const save = useMutation({
    mutationFn: () => api.correctRecord(pid, record.id, field, draft.trim() || null),
    onSuccess: () => { setEditing(false); qc.invalidateQueries({ queryKey: ['records', pid, docId] }) },
  })
  if (editing) {
    return (
      <form onSubmit={e => { e.preventDefault(); save.mutate() }} className="flex min-w-40 gap-1">
        <Input autoFocus className="h-7 text-xs" value={draft} onChange={e => setDraft(e.target.value)}
          onKeyDown={e => e.key === 'Escape' && setEditing(false)} aria-label={`Correct ${fieldLabel(field)}`} />
        <Button size="sm" type="submit" loading={save.isPending} className="h-7">Save</Button>
        {save.error && <span className="text-xs text-bad">{(save.error as Error).message}</span>}
      </form>
    )
  }
  const corrected = record.corrected_fields.includes(field)
  return (
    <button onClick={() => setEditing(true)} className="group flex w-full items-start gap-1 text-left" title="Click to correct">
      <span className={cn(value == null && 'italic text-subtle', corrected && 'text-info')}>
        {value == null ? (raw ? <span className="text-bad not-italic">invalid: “{raw}”</span> : '—') : String(value)}
      </span>
      <Pencil className="mt-0.5 h-3 w-3 shrink-0 opacity-0 group-hover:opacity-60" aria-hidden />
    </button>
  )
}

function DocumentDetail({ pid, doc }: { pid: string; doc: DocumentInfo }) {
  const { data, isLoading } = useQuery({ queryKey: ['records', pid, doc.id], queryFn: () => api.records(pid, doc.id) })
  const cols = doc.kind === 'fmea' ? FMEA_COLS : CP_COLS
  const ex = doc.extraction
  return (
    <Card className="min-w-0">
      <CardHeader
        title={<span className="flex items-center gap-2">{doc.filename} <Badge>r{doc.revision}</Badge></span>}
        description={ex ? `${ex.record_count} records · method: ${ex.method} · ${ex.duration_ms} ms · click any cell to correct an extraction error` : doc.error}
        actions={<>
          {ex?.provenance && <ProvenanceTag p={ex.provenance} prefix="Extraction:" />}
          <a className="text-xs text-brand hover:underline" href={api.documentFileUrl(pid, doc.id)} target="_blank" rel="noreferrer">Open original</a>
        </>}
      />
      {ex && ex.warnings.length > 0 && (
        <ul className="space-y-1 border-b border-border bg-warn-bg/50 px-4 py-2 text-xs text-warn">
          {groupPageMessages(ex.warnings).map((w, i) => <li key={i} className="flex gap-1.5"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{w}</li>)}
        </ul>
      )}
      {doc.status === 'processing' && doc.job_id && <JobProgress pid={pid} jobId={doc.job_id} />}
      {doc.status !== 'processing' && <MappingReview key={doc.job_id ?? ''} pid={pid} doc={doc} />}
      {isLoading ? <Spinner /> : !data?.length ? <Empty title="No records extracted" /> : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-surface-2 text-left text-muted">
              <tr>{cols.map(c => <th key={c} className="px-3 py-2 font-medium whitespace-nowrap">{fieldLabel(c)}</th>)}<th className="px-3 py-2 font-medium">Source</th></tr>
            </thead>
            <tbody className="divide-y divide-border">
              {data.map(r => (
                <tr key={r.id} className="align-top">
                  {cols.map(c => <td key={c} className="max-w-64 px-3 py-2"><EditableCell pid={pid} record={r} field={c} docId={doc.id} /></td>)}
                  <td className="px-3 py-2 whitespace-nowrap"><SourceLink projectId={pid} src={r.source} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {doc.kind === 'fmea' && doc.status !== 'processing' && <VisualAssessments pid={pid} docId={doc.id} />}
    </Card>
  )
}

export default function DocumentsPage() {
  const pid = useProjectId()
  const { data: docs, isLoading, error } = useQuery({
    queryKey: ['documents', pid], queryFn: () => api.documents(pid),
    refetchInterval: q => (q.state.data?.some(d => d.status === 'processing') ? 1500 : false),
  })
  const [selected, setSelected] = useState<string | null>(null)
  const current = useMemo(() => docs?.find(d => d.id === selected) ?? docs?.[0], [docs, selected])

  return (
    <div className="mx-auto max-w-7xl space-y-4">
      <PageHeader eyebrow="OP20 · Intake"
        title="Document workspace" description="Upload FMEAs and control plans in your own templates, review how their columns were interpreted, inspect the extracted records with their source references, and correct extraction errors before auditing." />
      <UploadPanel pid={pid} docs={docs ?? []} />
      <AgentPanel pid={pid} docs={docs ?? []} />
      <RunAuditPanel pid={pid} docs={docs ?? []} />
      {isLoading ? <Spinner /> : error ? <ErrorNote error={error} /> : !docs?.length ? (
        <Card><Empty icon={<FileText className="h-8 w-8" />} title="No documents yet">Upload a Process FMEA and a control plan to start.</Empty></Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[17rem_1fr]">
          <Card className="self-start">
            <CardHeader title="Documents" />
            <ul className="divide-y divide-border">
              {docs.map(d => {
                const Icon = d.filename.toLowerCase().endsWith('.pdf') ? FileText : FileSpreadsheet
                return (
                  <li key={d.id}>
                    <button onClick={() => setSelected(d.id)} className={cn('flex w-full items-start gap-2 px-3 py-2.5 text-left hover:bg-surface-2', current?.id === d.id && 'bg-brand/10')}>
                      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted" />
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium">{d.filename}</div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-1 text-xs text-muted">
                          <Badge tone={d.kind === 'fmea' ? 'info' : 'brand'}>{d.kind === 'fmea' ? 'FMEA' : 'Control plan'}</Badge>
                          <Badge>r{d.revision}</Badge>
                          <Badge tone={STATUS_TONE[d.status]}>{STATUS_LABEL[d.status]}</Badge>
                        </div>
                        <div className="mt-0.5 text-[11px] text-subtle">{fmtDate(d.uploaded_at)}</div>
                      </div>
                    </button>
                  </li>
                )
              })}
            </ul>
          </Card>
          {current && <DocumentDetail key={current.id} pid={pid} doc={current} />}
        </div>
      )}
    </div>
  )
}
