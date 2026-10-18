import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BrainCircuit, ClipboardPlus, Database, FlaskConical, Play } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, ErrorBar, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Disclaimer, ProvenanceTag } from '@/components/domain'
import { api } from '@/lib/api'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Input, PageHeader, Select, Spinner } from '@/components/ui'
import { VisionSetupNote } from '@/components/VisionSetup'
import { useProjectId } from '@/lib/hooks'
import { cn, pct } from '@/lib/utils'
import { APPROACH_LABEL, visionApi, type Approach, type CI, type EvaluationRun } from '@/lib/vision'

const fmtCI = (ci: CI) => (ci ? `${pct(ci[0])}–${pct(ci[1])}` : '')

function DatasetsPanel({ pid }: { pid: string }) {
  const qc = useQueryClient()
  const datasets = useQuery({ queryKey: ['datasets', pid], queryFn: () => visionApi.datasets(pid) })
  const batches = useQuery({ queryKey: ['batches', pid], queryFn: () => visionApi.batches(pid) })
  const [approach, setApproach] = useState<Approach>('normal_only')
  const [batchIds, setBatchIds] = useState<string[]>([])
  const eligible = (batches.data ?? []).filter(b => b.strategy === approach)
  const create = useMutation({
    mutationFn: () => visionApi.createDataset(pid, approach, approach === 'normal_only' ? [] : batchIds, `${APPROACH_LABEL[approach]} dataset`),
    onSuccess: () => { setBatchIds([]); qc.invalidateQueries({ queryKey: ['datasets', pid] }) },
  })
  return (
    <Card>
      <CardHeader title="Dataset versions" description="Immutable, hashed manifests. Leakage checks run before a dataset is created: no test images, no shared acquisition groups, no near-duplicates of test images, synthetic sources from the training split only." />
      <div className="space-y-3 p-4">
        <div className="flex flex-wrap items-end gap-2 text-xs">
          <label className="text-muted">Approach<Select className="mt-0.5 w-64" value={approach} onChange={e => { setApproach(e.target.value as Approach); setBatchIds([]) }}>
            {(Object.keys(APPROACH_LABEL) as Approach[]).map(a => <option key={a} value={a}>{APPROACH_LABEL[a]}</option>)}
          </Select></label>
          {approach !== 'normal_only' && (
            <div className="flex flex-wrap gap-2">
              {eligible.map(b => (
                <label key={b.id} className="flex items-center gap-1 rounded-full border border-border px-2 py-1">
                  <input type="checkbox" checked={batchIds.includes(b.id)} onChange={e => setBatchIds(ids => e.target.checked ? [...ids, b.id] : ids.filter(i => i !== b.id))} />
                  seed {b.seed} · {b.counts.generated ?? 0} samples
                </label>
              ))}
              {!eligible.length && <span className="text-subtle">No generation batch with this strategy yet.</span>}
            </div>
          )}
          <Button variant="primary" size="sm" loading={create.isPending} disabled={approach !== 'normal_only' && !batchIds.length} onClick={() => create.mutate()}>
            <Database className="h-3.5 w-3.5" /> Create dataset
          </Button>
        </div>
        <ErrorNote error={create.error} />
        <ul className="divide-y divide-border text-xs">
          {datasets.data?.filter(d => d.purpose !== 'real_test').map(d => (
            <li key={d.id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="font-medium">{d.name}</span>
              <Badge>{d.n_items} items</Badge>
              {d.synthetic && <Badge tone="warn">{d.n_synthetic} synthetic · {d.approval_policy}</Badge>}
              <Badge tone={d.leakage_checks.every(c => c.passed) ? 'ok' : 'bad'} title={d.leakage_checks.map(c => `${c.name}: ${c.passed ? 'pass' : 'FAIL'}`).join('\n')}>
                leakage checks {d.leakage_checks.filter(c => c.passed).length}/{d.leakage_checks.length}
              </Badge>
              <code className="ml-auto text-[10px] text-subtle">sha256 {d.manifest_sha256.slice(0, 12)}…</code>
            </li>
          ))}
        </ul>
      </div>
    </Card>
  )
}

/** Adapt a normal-only detector with a synthetic-data classifier: z(PatchCore) + z(logit) on validation normals. */
function FusionForm({ pid }: { pid: string }) {
  const qc = useQueryClient()
  const models = useQuery({ queryKey: ['models', pid], queryFn: () => visionApi.models(pid) })
  const ready = (models.data ?? []).filter(m => m.status === 'ready')
  const pcs = ready.filter(m => m.method === 'patchcore_resnet18')
  const heads = ready.filter(m => m.method === 'patch_classifier_resnet18')
  const [pc, setPc] = useState('')
  const [head, setHead] = useState('')
  const pcId = pc || pcs[0]?.id || ''
  const headModel = heads.find(m => m.id === (head || heads[0]?.id))
  const fuse = useMutation({
    mutationFn: () => visionApi.createModel(pid, headModel!.dataset_version_id, `${headModel!.name} + PatchCore`, headModel!.seed,
      { ...headModel!.config, fusion_of: { patchcore: pcId, classifier: headModel!.id } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['models', pid] }),
  })
  if (!pcs.length || !heads.length) return null
  return (
    <div className="flex flex-wrap items-end gap-2 rounded-lg border border-dashed border-border p-2 text-xs">
      <span className="w-full text-muted">Adapt a normal-only detector with a synthetic-defect classifier (scores standardised on validation normals, equal weights).</span>
      <Select className="w-64" value={pcId} onChange={e => setPc(e.target.value)} aria-label="Normal-only model">{pcs.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}</Select>
      <Select className="w-64" value={headModel?.id ?? ''} onChange={e => setHead(e.target.value)} aria-label="Classifier model">{heads.map(m => <option key={m.id} value={m.id}>{m.name}</option>)}</Select>
      <Button size="sm" loading={fuse.isPending} onClick={() => fuse.mutate()}>Create adapted model</Button>
      <ErrorNote error={fuse.error} />
    </div>
  )
}

function ModelsPanel({ pid }: { pid: string }) {
  const qc = useQueryClient()
  const datasets = useQuery({ queryKey: ['datasets', pid], queryFn: () => visionApi.datasets(pid) })
  const models = useQuery({ queryKey: ['models', pid], queryFn: () => visionApi.models(pid), refetchInterval: q => (q.state.data?.some(m => m.status === 'queued' || m.status === 'training') ? 3000 : false) })
  const [ds, setDs] = useState('')
  const [seed, setSeed] = useState(0)
  const [epochs, setEpochs] = useState(25)
  const [selected, setSelected] = useState<string[]>([])
  const trainable = (datasets.data ?? []).filter(d => d.purpose !== 'real_test')
  const dsId = ds || trainable[0]?.id || ''
  const train = useMutation({
    mutationFn: () => visionApi.createModel(pid, dsId, `${APPROACH_LABEL[trainable.find(d => d.id === dsId)!.purpose as Approach]} (seed ${seed})`, seed, { epochs }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['models', pid] }),
  })
  const evaluate = useMutation({
    mutationFn: () => visionApi.createEvaluation(pid, selected),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['evaluations', pid] }); qc.invalidateQueries({ queryKey: ['feedback', pid] }) },
  })
  return (
    <Card>
      <CardHeader title="Inspection models" description="Shared frozen ResNet-18 features: approach A uses a normal-only PatchCore memory bank; synthetic approaches train the same patch classifier. Thresholds are calibrated on validation normals only." />
      <div className="space-y-3 p-4">
        <div className="flex flex-wrap items-end gap-2 text-xs">
          <label className="text-muted">Dataset<Select className="mt-0.5 w-72" value={dsId} onChange={e => setDs(e.target.value)}>
            {!trainable.length && <option value="">Create a dataset first</option>}
            {trainable.map(d => <option key={d.id} value={d.id}>{d.name} ({d.n_items})</option>)}
          </Select></label>
          <label className="text-muted">Seed<Input type="number" className="mt-0.5 w-20" value={seed} onChange={e => setSeed(Number(e.target.value))} /></label>
          <label className="text-muted">Epochs<Input type="number" min={1} max={200} className="mt-0.5 w-20" value={epochs} onChange={e => setEpochs(Number(e.target.value))} /></label>
          <Button size="sm" variant="primary" disabled={!dsId} loading={train.isPending} onClick={() => train.mutate()}><BrainCircuit className="h-3.5 w-3.5" /> Train (background job)</Button>
        </div>
        <FusionForm pid={pid} />
        <ErrorNote error={train.error ?? evaluate.error} />
        {models.isLoading ? <Spinner /> : !models.data?.length ? <p className="text-xs text-subtle">No models yet.</p> : (
          <table className="w-full text-xs">
            <thead className="text-left text-muted"><tr><th className="py-1" /><th>Model</th><th>Method</th><th>Status</th><th>Threshold</th><th>Training</th></tr></thead>
            <tbody className="divide-y divide-border">
              {models.data.map(m => (
                <tr key={m.id}>
                  <td className="py-1.5"><input type="checkbox" disabled={m.status !== 'ready'} checked={selected.includes(m.id)} aria-label={`Select ${m.name}`}
                    onChange={e => setSelected(s => e.target.checked ? [...s, m.id] : s.filter(x => x !== m.id))} /></td>
                  <td>{m.name} <Badge tone="warn">experimental</Badge></td>
                  <td className="font-mono text-[11px] text-muted">{m.method}</td>
                  <td><Badge tone={m.status === 'ready' ? 'ok' : m.status === 'failed' ? 'bad' : 'info'} title={m.error ?? ''}>{m.status}</Badge></td>
                  <td className="font-mono">{m.threshold?.toFixed(4) ?? '—'}</td>
                  <td className="text-muted">{m.training_metrics.train_seconds ? `${m.training_metrics.train_seconds} s` : ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <Button size="sm" disabled={!selected.length} loading={evaluate.isPending} onClick={() => evaluate.mutate()}>
          <FlaskConical className="h-3.5 w-3.5" /> Evaluate {selected.length || ''} on held-out real defects
        </Button>
      </div>
    </Card>
  )
}

function EvaluationResults({ run }: { run: EvaluationRun }) {
  const rows = Object.entries(run.results).map(([id, r]) => ({ id, ...r }))
  const chart = rows.map(r => ({
    name: r.model.replace(/ \(seed \d+\)/, ` s${r.seed}`),
    recall: r.metrics.recall ?? 0,
    recallErr: r.metrics.recall_ci95 ? [(r.metrics.recall ?? 0) - r.metrics.recall_ci95[0], r.metrics.recall_ci95[1] - (r.metrics.recall ?? 0)] : [0, 0],
    auroc: r.metrics.image_auroc ?? 0,
    frr: r.metrics.false_reject_rate ?? 0,
  }))
  const fmKeys = Array.from(new Set(rows.flatMap(r => Object.keys(r.metrics.per_category))))
  return (
    <div className="space-y-4">
      <div className="h-72" role="img" aria-label="Recall with 95% interval, image AUROC and false-reject rate per model; exact values are in the table below">
        <ResponsiveContainer>
          <BarChart data={chart} margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
            <XAxis dataKey="name" tick={{ fontSize: 10, fill: 'var(--muted)' }} interval={0} />
            <YAxis domain={[0, 1]} tickFormatter={v => `${Math.round(v * 100)}%`} tick={{ fontSize: 10, fill: 'var(--muted)' }} />
            <Tooltip formatter={v => pct(Number(v), 1)} contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', fontSize: 12 }} />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            <Bar dataKey="recall" name="Recall @ threshold" fill="var(--series-1)" radius={[3, 3, 0, 0]}>
              <ErrorBar dataKey="recallErr" width={4} stroke="var(--text)" />
            </Bar>
            <Bar dataKey="auroc" name="Image AUROC" fill="var(--series-2)" radius={[3, 3, 0, 0]} />
            <Bar dataKey="frr" name="False-reject rate" fill="var(--series-3)" radius={[3, 3, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-surface-2 text-left text-muted">
            <tr>{['Model', 'Recall (95% CI)', 'Precision', 'False-reject rate', 'FN', 'Image AUROC (95% CI)', 'Pixel AUROC', 'ms/img', ...fmKeys].map(h => <th key={h} className="px-2 py-1.5 font-medium whitespace-nowrap">{h}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map(r => (
              <tr key={r.id}>
                <td className="px-2 py-1.5 whitespace-nowrap">{r.model}</td>
                <td className="px-2">{pct(r.metrics.recall, 1)} <span className="text-subtle">{fmtCI(r.metrics.recall_ci95)}</span></td>
                <td className="px-2">{pct(r.metrics.precision, 1)}</td>
                <td className="px-2">{pct(r.metrics.false_reject_rate, 1)} <span className="text-subtle">({r.metrics.fp}/{r.metrics.n_normal})</span></td>
                <td className="px-2">{r.metrics.false_negatives}/{r.metrics.n_defect}</td>
                <td className="px-2">{r.metrics.image_auroc?.toFixed(3)} <span className="text-subtle">{r.metrics.image_auroc_ci95 ? `${r.metrics.image_auroc_ci95[0].toFixed(2)}–${r.metrics.image_auroc_ci95[1].toFixed(2)}` : ''}</span></td>
                <td className="px-2">{r.metrics.pixel_auroc?.toFixed(3) ?? '—'}</td>
                <td className="px-2">{r.metrics.latency_ms_per_image}</td>
                {fmKeys.map(k => <td key={k} className="px-2">{r.metrics.per_category[k] ? `${r.metrics.per_category[k].detected}/${r.metrics.per_category[k].n}` : '—'}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {run.notes.map((n, i) => <Disclaimer key={i}>{n}</Disclaimer>)}
    </div>
  )
}

function FeedbackPanel({ pid }: { pid: string }) {
  const qc = useQueryClient()
  const feedback = useQuery({ queryKey: ['feedback', pid], queryFn: () => visionApi.feedback(pid) })
  const actions = useQuery({ queryKey: ['actions', pid], queryFn: () => api.actions(pid) })
  const [created, setCreated] = useState<Record<string, string>>({})
  const existing = (id: string) => created[id] || actions.data?.find(a => a.feedback_id === id && a.status !== 'rejected')?.id
  const review = useMutation({
    mutationFn: ({ id, status }: { id: string; status: 'accepted' | 'dismissed' }) => visionApi.reviewFeedback(pid, id, status),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['feedback', pid] }),
  })
  const action = useMutation({
    mutationFn: (id: string) => visionApi.feedbackAction(pid, id),
    onSuccess: (ca, id) => { setCreated(c => ({ ...c, [id]: ca.id })); qc.invalidateQueries({ queryKey: ['actions', pid] }); qc.invalidateQueries({ queryKey: ['agent-runs', pid] }) },
  })
  if (!feedback.data?.length) return null
  return (
    <Card>
      <CardHeader title="Inspection performance → FMEA feedback" description="Measured detection of real defects per failure mode. Foundry never changes FMEA detection ratings; below-target performance can be turned into a draft corrective action for engineering review." />
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-surface-2 text-left text-muted"><tr>{['FM', 'Failure mode', 'Model', 'Real defects detected', 'Recall (95% CI)', 'Assessment', 'Review', ''].map(h => <th key={h} className="px-3 py-1.5 font-medium">{h}</th>)}</tr></thead>
          <tbody className="divide-y divide-border">
            {feedback.data.map(f => (
              <tr key={f.id} className="align-top">
                <td className="px-3 py-1.5 font-mono">{f.fmea_key}</td>
                <td className="max-w-md px-3 py-1.5">
                  <div>{f.failure_mode}</div>
                  {f.interpretation && <p className="mt-1 text-[11px] leading-snug text-muted">{f.interpretation} <ProvenanceTag p={f.interpretation_provenance} /></p>}
                </td>
                <td className="px-3 py-1.5 text-muted">{f.model_name}</td>
                <td className="px-3 py-1.5">{f.detected}/{f.n_real_defects}</td>
                <td className="px-3 py-1.5">{pct(f.recall, 1)} <span className="text-subtle">{f.recall_ci ? `${pct(f.recall_ci[0])}–${pct(f.recall_ci[1])}` : ''}</span></td>
                <td className="px-3 py-1.5"><Badge tone={f.adequate === null ? undefined : f.adequate ? 'ok' : 'bad'} title={f.limitations.join('\n')}>{f.adequate === null ? 'too few examples' : f.adequate ? 'meets target' : 'below target'}</Badge></td>
                <td className="px-3 py-1.5 whitespace-nowrap">
                  {f.review_status === 'open' ? (
                    <span className="flex gap-1">
                      <Button size="sm" className="h-7" onClick={() => review.mutate({ id: f.id, status: 'accepted' })}>Accept</Button>
                      <Button size="sm" className="h-7" onClick={() => review.mutate({ id: f.id, status: 'dismissed' })}>Dismiss</Button>
                    </span>
                  ) : <Badge>{f.review_status} · {f.reviewed_by}</Badge>}
                </td>
                <td className="px-3 py-1.5">
                  {f.adequate === false && (existing(f.id)
                    ? <Link className="text-brand hover:underline" to={`/p/${pid}/actions?action=${existing(f.id)}`}>Open draft action</Link>
                    : <Button size="sm" className="h-7" loading={action.isPending && action.variables === f.id} onClick={() => action.mutate(f.id)}><ClipboardPlus className="h-3.5 w-3.5" /> Draft action</Button>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="p-3"><ErrorNote error={action.error ?? review.error} /></div>
    </Card>
  )
}

export default function ModelsPage() {
  const pid = useProjectId()
  const evaluations = useQuery({ queryKey: ['evaluations', pid], queryFn: () => visionApi.evaluations(pid), refetchInterval: q => (q.state.data?.some(e => e.status === 'running') ? 3000 : false) })
  const [sel, setSel] = useState<string | null>(null)
  const current = evaluations.data?.find(e => e.id === sel) ?? evaluations.data?.find(e => e.status === 'completed')
  return (
    <div className="mx-auto max-w-7xl space-y-4">
      <PageHeader eyebrow="OP80 · Model Lab" title="Training & real-defect evaluation"
        description="Compare normal-only, random-synthetic and FMEA-guided inspection models on the same held-out real defects, then feed measured performance back to the failure modes." />
      <VisionSetupNote pid={pid} need="images" />
      <DatasetsPanel pid={pid} />
      <ModelsPanel pid={pid} />
      <Card>
        <CardHeader title="Held-out real-defect evaluation" description="Real defect and normal test images never used for generation, training or thresholds."
          actions={evaluations.data && evaluations.data.length > 1 && (
            <Select value={current?.id ?? ''} onChange={e => setSel(e.target.value)} className="h-8 w-64 text-xs" aria-label="Evaluation run">
              {evaluations.data.map(e => <option key={e.id} value={e.id}>{new Date(e.created_at).toLocaleString()} · {e.model_ids.length} models · {e.status}</option>)}
            </Select>
          )} />
        <div className={cn('p-4', !current && 'p-0')}>
          {evaluations.isLoading ? <Spinner /> : current ? <EvaluationResults run={current} />
            : <Empty icon={<Play className="h-8 w-8" />} title="No evaluation yet">Train models, select them and evaluate on the held-out real defects.</Empty>}
        </div>
      </Card>
      <FeedbackPanel pid={pid} />
    </div>
  )
}
