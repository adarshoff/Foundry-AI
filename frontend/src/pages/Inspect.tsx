import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Camera, CheckCircle2, HelpCircle, XCircle } from 'lucide-react'
import { useState } from 'react'
import { Disclaimer } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Input, PageHeader, Select } from '@/components/ui'
import { VisionSetupNote } from '@/components/VisionSetup'
import { useProjectId } from '@/lib/hooks'
import { cn, fmtDate } from '@/lib/utils'
import { APPROACH_LABEL, visionApi, type InspectionResult } from '@/lib/vision'

const OUTCOME = {
  pass_candidate: { label: 'Pass candidate', tone: 'ok' as const },
  manual_inspection: { label: 'Requires manual inspection', tone: 'warn' as const },
  potential_defect: { label: 'Potential defect detected', tone: 'bad' as const },
}

function ResultView({ pid, r }: { pid: string; r: InspectionResult }) {
  const qc = useQueryClient()
  const [note, setNote] = useState('')
  const decide = useMutation({
    mutationFn: (d: 'confirmed_defect' | 'no_defect' | 'uncertain') => visionApi.decide(pid, r.id, d, note || undefined),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['inspections', pid] }),
  })
  const ratio = Math.min(r.score / (r.threshold || 1), 1.6)
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="relative overflow-hidden rounded-lg border border-border">
        <img src={visionApi.heatmapUrl(pid, r.id)} alt="Anomaly heatmap overlaid on the inspected image" className="w-full" />
      </div>
      <div className="space-y-3 text-sm">
        <Badge tone={OUTCOME[r.outcome].tone} className="text-sm">{OUTCOME[r.outcome].label}</Badge>
        <div>
          <div className="flex justify-between text-xs text-muted"><span>Anomaly score {r.score.toFixed(4)}</span><span>threshold {r.threshold.toFixed(4)}</span></div>
          <div className="relative mt-1 h-2 rounded-full bg-surface-2">
            <div className={cn('h-full rounded-full', r.outcome === 'potential_defect' ? 'bg-bad' : r.outcome === 'manual_inspection' ? 'bg-warn' : 'bg-ok')} style={{ width: `${(ratio / 1.6) * 100}%` }} />
            <div className="absolute top-[-3px] h-3.5 w-0.5 bg-text" style={{ left: `${100 / 1.6}%` }} title="threshold" />
          </div>
          <p className="mt-1 text-xs text-subtle">{r.boxes.length} region(s) above threshold · {r.latency_ms} ms</p>
        </div>
        {r.human_decision ? (
          <div className="rounded-lg border border-border p-3 text-xs">
            Decision: <b>{r.human_decision.replace('_', ' ')}</b> by {r.decided_by}
            {r.draft_ncr && <p className="mt-1 text-warn">Draft non-conformance record created (not issued). Disposition per approved product rules.</p>}
          </div>
        ) : (
          <div className="space-y-2">
            <Input placeholder="Note (optional)" value={note} onChange={e => setNote(e.target.value)} aria-label="Decision note" />
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="danger" loading={decide.isPending} onClick={() => decide.mutate('confirmed_defect')}><XCircle className="h-3.5 w-3.5" /> Confirm defect</Button>
              <Button size="sm" variant="success" loading={decide.isPending} onClick={() => decide.mutate('no_defect')}><CheckCircle2 className="h-3.5 w-3.5" /> No defect</Button>
              <Button size="sm" loading={decide.isPending} onClick={() => decide.mutate('uncertain')}><HelpCircle className="h-3.5 w-3.5" /> Uncertain</Button>
            </div>
            <ErrorNote error={decide.error} />
          </div>
        )}
        <Disclaimer>Experimental model output is a triage suggestion only. It never makes scrap, rework or release decisions.</Disclaimer>
      </div>
    </div>
  )
}

export default function InspectPage() {
  const pid = useProjectId()
  const qc = useQueryClient()
  const models = useQuery({ queryKey: ['models', pid], queryFn: () => visionApi.models(pid) })
  const views = useQuery({ queryKey: ['views', pid], queryFn: () => visionApi.views(pid) })
  const history = useQuery({ queryKey: ['inspections', pid], queryFn: () => visionApi.inspections(pid) })
  const ready = (models.data ?? []).filter(m => m.status === 'ready')
  const [modelId, setModel] = useState('')
  const [viewId, setView] = useState('')
  const [current, setCurrent] = useState<string | null>(null)
  const mid = modelId || ready[0]?.id || ''
  const vid = viewId || views.data?.[0]?.id || ''
  const run = useMutation({
    mutationFn: (file: File) => visionApi.inspect(pid, mid, vid, file),
    onSuccess: r => { setCurrent(r.id); qc.invalidateQueries({ queryKey: ['inspections', pid] }) },
  })
  const shown = history.data?.find(r => r.id === current) ?? history.data?.[0]
  return (
    <div className="mx-auto max-w-7xl space-y-4">
      <PageHeader eyebrow="OP90 · Inspect" title="Visual inspection workspace" description="Run a trained inspection model on a new product image, review the anomaly map and record a human decision." />
      <VisionSetupNote pid={pid} need="model" />
      <Card>
        <CardHeader title="Inspect an image" />
        <div className="flex flex-wrap items-end gap-2 p-4 text-xs">
          <label className="text-muted">Model<Select className="mt-0.5 w-80" value={mid} onChange={e => setModel(e.target.value)}>
            {!ready.length && <option value="">No trained model</option>}
            {ready.map(m => <option key={m.id} value={m.id}>{m.name} · {APPROACH_LABEL[m.approach]}</option>)}
          </Select></label>
          <label className="text-muted">Camera view<Select className="mt-0.5 w-56" value={vid} onChange={e => setView(e.target.value)}>
            {views.data?.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}
          </Select></label>
          <label className={cn('inline-flex cursor-pointer items-center gap-2 rounded-full bg-brand px-4 py-2 text-sm text-brand-fg', (!mid || !vid) && 'pointer-events-none opacity-50')}>
            <Camera className="h-4 w-4" /> {run.isPending ? 'Inspecting…' : 'Upload & inspect'}
            <input type="file" accept=".png,.jpg,.jpeg,.bmp" className="sr-only" onChange={e => e.target.files?.[0] && run.mutate(e.target.files[0])} />
          </label>
        </div>
        <div className="px-4 pb-3"><ErrorNote error={run.error} /></div>
      </Card>
      <Card>
        <CardHeader title="Result" />
        <div className="p-4">{shown ? <ResultView key={shown.id} pid={pid} r={shown} /> : <Empty title="No inspections yet">Upload an image to run the selected model.</Empty>}</div>
      </Card>
      {history.data && history.data.length > 1 && (
        <Card>
          <CardHeader title="History" />
          <ul className="divide-y divide-border text-xs">
            {history.data.map(r => (
              <li key={r.id}><button className="flex w-full items-center gap-3 px-4 py-2 text-left hover:bg-surface-2" onClick={() => setCurrent(r.id)}>
                <Badge tone={OUTCOME[r.outcome].tone}>{OUTCOME[r.outcome].label}</Badge>
                <span className="font-mono">{r.score.toFixed(4)}</span>
                <span className="text-muted">{r.human_decision ? r.human_decision.replace('_', ' ') : 'awaiting decision'}</span>
                <span className="ml-auto text-subtle">{fmtDate(r.created_at)}</span>
              </button></li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  )
}
