import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ImagePlus, MousePointerClick, Play, ShieldCheck, Sparkles, Split, Undo2, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Disclaimer, ProvenanceTag } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Input, PageHeader, Select, Spinner } from '@/components/ui'
import { VisionSetupNote } from '@/components/VisionSetup'
import { api } from '@/lib/api'
import { useProjectId } from '@/lib/hooks'
import type { VisualAssessment } from '@/lib/types'
import { cn } from '@/lib/utils'
import { visionApi, type DefectSpec, type ImageRegion, type Strategy, type SyntheticImage } from '@/lib/vision'

function useVision(pid: string) {
  const views = useQuery({ queryKey: ['views', pid], queryFn: () => visionApi.views(pid) })
  const images = useQuery({ queryKey: ['images', pid], queryFn: () => visionApi.images(pid) })
  const regions = useQuery({ queryKey: ['regions', pid], queryFn: () => visionApi.regions(pid) })
  const specs = useQuery({ queryKey: ['specs', pid], queryFn: () => visionApi.specs(pid) })
  const assessments = useQuery({ queryKey: ['visual', pid], queryFn: () => api.visualAssessments(pid) })
  return { views, images, regions, specs, assessments }
}

/* ------------------------------------------------------------------------------------------------ */

function ImagesPanel({ pid, viewId, setViewId }: { pid: string; viewId: string; setViewId: (v: string) => void }) {
  const qc = useQueryClient()
  const { views, images } = useVision(pid)
  const [name, setName] = useState('')
  const [role, setRole] = useState<'normal' | 'holdout' | 'real_defect'>('normal')
  const [label, setLabel] = useState('')
  const refresh = () => { qc.invalidateQueries({ queryKey: ['images', pid] }); qc.invalidateQueries({ queryKey: ['views', pid] }) }
  const create = useMutation({ mutationFn: () => visionApi.createView(pid, name), onSuccess: v => { setName(''); setViewId(v.id); refresh() } })
  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      for (const f of files) {
        await visionApi.uploadImage(pid, viewId, f, role === 'holdout' ? 'normal' : role, { holdout: role === 'holdout', label: role === 'real_defect' ? label : undefined })
      }
    },
    onSuccess: refresh,
  })
  const split = useMutation({ mutationFn: () => visionApi.assignSplits(pid), onSuccess: refresh })
  const counts = useMemo(() => {
    const c: Record<string, number> = {}
    for (const i of images.data ?? []) if (i.view_id === viewId && i.role !== 'inspection') c[`${i.role}:${i.split ?? 'unsplit'}`] = (c[`${i.role}:${i.split ?? 'unsplit'}`] ?? 0) + 1
    return c
  }, [images.data, viewId])
  const unsplit = counts['normal:unsplit'] ?? 0
  return (
    <Card>
      <CardHeader title="Product images" description="Normal images train and calibrate models; real defect images are held-out test data only and can never be used for generation or training." />
      <div className="space-y-3 p-4">
        <div className="flex flex-wrap gap-2">
          <Select value={viewId} onChange={e => setViewId(e.target.value)} aria-label="Camera view" className="max-w-xs">
            {!views.data?.length && <option value="">No camera view yet</option>}
            {views.data?.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}
          </Select>
          <form className="flex gap-2" onSubmit={e => { e.preventDefault(); if (name.trim()) create.mutate() }}>
            <Input placeholder="New camera view / fixture" value={name} onChange={e => setName(e.target.value)} className="w-56" aria-label="New view name" />
            <Button size="sm" type="submit" disabled={!name.trim()} loading={create.isPending}>Add view</Button>
          </form>
        </div>
        {viewId && (
          <div className="flex flex-wrap items-center gap-2">
            <Select value={role} onChange={e => setRole(e.target.value as typeof role)} className="w-56" aria-label="Image role">
              <option value="normal">Normal (train / validation)</option>
              <option value="holdout">Normal, held-out test</option>
              <option value="real_defect">Real defect (held-out test)</option>
            </Select>
            {role === 'real_defect' && <Input className="w-40" placeholder="Defect label" value={label} onChange={e => setLabel(e.target.value)} aria-label="Defect label" />}
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-full border border-border px-3 py-1.5 text-sm">
              <ImagePlus className="h-4 w-4" /> {upload.isPending ? 'Uploading…' : 'Upload images'}
              <input type="file" multiple accept=".png,.jpg,.jpeg,.bmp" className="sr-only" disabled={role === 'real_defect' && !label}
                onChange={e => e.target.files?.length && upload.mutate(Array.from(e.target.files))} />
            </label>
            <Button size="sm" disabled={!unsplit} loading={split.isPending} onClick={() => split.mutate()}>
              <Split className="h-3.5 w-3.5" /> Split {unsplit} normal image{unsplit === 1 ? '' : 's'} train / val
            </Button>
          </div>
        )}
        <div className="flex flex-wrap gap-2 text-xs">
          {Object.entries(counts).sort().map(([k, n]) => <Badge key={k} tone={k.startsWith('real') ? 'bad' : k.endsWith('test') ? 'info' : undefined}>{k.replace(':', ' · ')}: {n}</Badge>)}
        </div>
        <ErrorNote error={create.error ?? upload.error ?? split.error} />
      </div>
    </Card>
  )
}

/* ------------------------------------------------------------------------------------------------ */

const REGION_COLOR = { approved: 'var(--ok)', proposed: 'var(--warn)' }

function RegionEditor({ pid, viewId, candidates }: { pid: string; viewId: string; candidates: VisualAssessment[] }) {
  const qc = useQueryClient()
  const { images, regions } = useVision(pid)
  const ref = (images.data ?? []).find(i => i.view_id === viewId && i.role === 'normal' && i.split === 'train')
  const viewRegions = (regions.data ?? []).filter(r => r.view_id === viewId)
  const [points, setPoints] = useState<[number, number][]>([])
  const [name, setName] = useState('')
  const [fms, setFms] = useState<string[]>([])
  const refresh = () => qc.invalidateQueries({ queryKey: ['regions', pid] })
  const save = useMutation({
    mutationFn: () => visionApi.createRegion(pid, { view_id: viewId, name, polygon: points, fmea_record_ids: fms }),
    onSuccess: () => { setPoints([]); setName(''); setFms([]); refresh() },
  })
  const approve = useMutation({ mutationFn: (id: string) => visionApi.approveRegion(pid, id), onSuccess: refresh })
  if (!ref) return <Card><CardHeader title="Image regions" /><Empty title="No normal training image yet">Upload normal images and split them to draw regions.</Empty></Card>
  const poly = (pts: [number, number][]) => pts.map(([x, y]) => `${x * 1000},${y * 1000}`).join(' ')
  return (
    <Card>
      <CardHeader title="Image regions (engineer-approved)" description="Click on the reference image to outline where a failure mode can occur. Regions are drawn on normal training images; 3D model coordinates are never assumed to match image pixels." />
      <div className="grid gap-4 p-4 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="relative overflow-hidden rounded-lg border border-border bg-black/40">
          <img src={visionApi.imageUrl(pid, ref.id)} alt="Reference normal image" className="block w-full select-none" draggable={false} />
          <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" className="absolute inset-0 h-full w-full cursor-crosshair"
            onClick={e => {
              const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect()
              setPoints(p => [...p, [+((e.clientX - r.left) / r.width).toFixed(4), +((e.clientY - r.top) / r.height).toFixed(4)]])
            }}>
            {viewRegions.map(r => (
              <polygon key={r.id} points={poly(r.polygon)} fill={REGION_COLOR[r.status]} fillOpacity={0.15} stroke={REGION_COLOR[r.status]} strokeWidth={4} vectorEffect="non-scaling-stroke" />
            ))}
            {points.length > 0 && <polyline points={poly(points)} fill="var(--g-blue)" fillOpacity={0.15} stroke="var(--g-blue)" strokeWidth={2} vectorEffect="non-scaling-stroke" />}
            {points.map(([x, y], i) => <circle key={i} cx={x * 1000} cy={y * 1000} r={7} fill="var(--g-blue)" />)}
          </svg>
        </div>
        <div className="space-y-3 text-sm">
          <div className="rounded-lg border border-border p-3">
            <div className="flex items-center gap-2 text-xs text-muted"><MousePointerClick className="h-3.5 w-3.5" /> {points.length} point{points.length === 1 ? '' : 's'} placed
              {points.length > 0 && <button className="ml-auto text-muted hover:text-text" onClick={() => setPoints(p => p.slice(0, -1))} aria-label="Undo last point"><Undo2 className="h-3.5 w-3.5" /></button>}</div>
            <Input className="mt-2" placeholder="Region name, e.g. Mounting joint" value={name} onChange={e => setName(e.target.value)} aria-label="Region name" />
            <div className="mt-2 max-h-36 space-y-1 overflow-y-auto">
              {candidates.map(a => (
                <label key={a.id} className="flex items-start gap-2 text-xs">
                  <input type="checkbox" checked={fms.includes(a.fmea_record_id)} onChange={e => setFms(f => e.target.checked ? [...f, a.fmea_record_id] : f.filter(x => x !== a.fmea_record_id))} />
                  <span><span className="font-mono">{a.fmea_key}</span> {a.failure_mode}</span>
                </label>
              ))}
              {!candidates.length && <p className="text-xs text-subtle">Approve camera-inspectable failure modes in the document workspace first.</p>}
            </div>
            <Button size="sm" variant="primary" className="mt-2 w-full" disabled={points.length < 3 || !name.trim()} loading={save.isPending} onClick={() => save.mutate()}>Save region (proposed)</Button>
            <ErrorNote error={save.error} />
          </div>
          <ul className="space-y-1.5">
            {viewRegions.map(r => (
              <li key={r.id} className="flex items-center gap-2 rounded-md border border-border px-2 py-1.5 text-xs">
                <span className="h-2 w-2 rounded-full" style={{ background: REGION_COLOR[r.status] }} />
                <span className="flex-1">{r.name} <span className="text-subtle">· {r.fmea_record_ids.length} FM</span></span>
                {r.status === 'approved' ? <Badge tone="ok">approved</Badge> : <Button size="sm" onClick={() => approve.mutate(r.id)}>Approve</Button>}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Card>
  )
}

/* ------------------------------------------------------------------------------------------------ */

function SpecCard({ pid, spec, regions }: { pid: string; spec: DefectSpec; regions: ImageRegion[] }) {
  const qc = useQueryClient()
  const [appearance, setAppearance] = useState(spec.appearance)
  const [size, setSize] = useState<[number, number]>([spec.variation.size_min, spec.variation.size_max])
  const [region, setRegion] = useState(spec.region_id ?? '')
  const refresh = () => qc.invalidateQueries({ queryKey: ['specs', pid] })
  const save = useMutation({
    mutationFn: () => visionApi.editSpec(pid, spec.id, { appearance, region_id: region || null, variation: { ...spec.variation, size_min: size[0], size_max: size[1] } }),
    onSuccess: refresh,
  })
  const approve = useMutation({ mutationFn: () => visionApi.approveSpec(pid, spec.id), onSuccess: refresh })
  const draft = spec.status === 'draft'
  return (
    <div className="rounded-lg border border-border p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono font-semibold">{spec.fmea_key}</span>
        <Badge tone="info">{spec.defect_category}</Badge>
        <Badge tone={spec.status === 'approved' ? 'ok' : 'warn'}>{spec.status}{spec.approved_by ? ` · ${spec.approved_by}` : ''}</Badge>
        <ProvenanceTag p={spec.provenance} />
      </div>
      <p className="mt-1.5 text-muted">FMEA: “{spec.source_quote}”</p>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        <label className="text-muted">Intended appearance
          <Input className="mt-0.5 h-8 text-xs" value={appearance} disabled={!draft} onChange={e => setAppearance(e.target.value)} />
        </label>
        <label className="text-muted">Approved region
          <Select className="mt-0.5 h-8 text-xs" value={region} disabled={!draft} onChange={e => setRegion(e.target.value)}>
            <option value="">— none —</option>
            {regions.map(r => <option key={r.id} value={r.id}>{r.name} ({r.status})</option>)}
          </Select>
        </label>
        <label className="text-muted">Size range (fraction of image side)
          <span className="mt-0.5 flex gap-1">
            {[0, 1].map(i => <Input key={i} type="number" step="0.01" min="0.005" max="0.6" className="h-8 text-xs" value={size[i]} disabled={!draft}
              onChange={e => setSize(s => (i === 0 ? [Number(e.target.value), s[1]] : [s[0], Number(e.target.value)]))} />)}
          </span>
        </label>
        <div className="text-muted">Constraints<ul className="mt-0.5 list-disc pl-4 text-text">{spec.constraints.map((c, i) => <li key={i}>{c}</li>)}</ul></div>
      </div>
      {draft && (
        <div className="mt-2 flex gap-2">
          <Button size="sm" loading={save.isPending} onClick={() => save.mutate()}>Save edits</Button>
          <Button size="sm" variant="primary" loading={approve.isPending} onClick={() => approve.mutate()}><Check className="h-3.5 w-3.5" /> Approve spec</Button>
        </div>
      )}
      <ErrorNote error={save.error ?? approve.error} />
    </div>
  )
}

function SpecsPanel({ pid, candidates }: { pid: string; candidates: VisualAssessment[] }) {
  const qc = useQueryClient()
  const { specs, regions } = useVision(pid)
  const create = useMutation({
    mutationFn: ({ a, region }: { a: VisualAssessment; region: string | null }) => visionApi.createSpec(pid, a.id, region),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['specs', pid] }),
  })
  const approvedRegions = (regions.data ?? []).filter(r => r.status === 'approved')
  return (
    <Card>
      <CardHeader title="FMEA-guided defect specifications" description="One specification per approved, camera-inspectable failure mode: category, appearance, size bounds and the approved region. Approval is required before generation." />
      <div className="space-y-3 p-4">
        <div className="flex flex-wrap gap-2">
          {candidates.filter(a => !specs.data?.some(s => s.assessment_id === a.id)).map(a => {
            const region = approvedRegions.find(r => r.fmea_record_ids.includes(a.fmea_record_id))
            return (
              <Button key={a.id} size="sm" loading={create.isPending && create.variables?.a.id === a.id} onClick={() => create.mutate({ a, region: region?.id ?? null })}>
                <Sparkles className="h-3.5 w-3.5" /> Draft spec · {a.fmea_key}
              </Button>
            )
          })}
        </div>
        <ErrorNote error={create.error} />
        {specs.data?.map(s => <SpecCard key={s.id} pid={pid} spec={s} regions={regions.data ?? []} />)}
        {!specs.data?.length && <p className="text-xs text-subtle">No specifications yet.</p>}
      </div>
    </Card>
  )
}

/* ------------------------------------------------------------------------------------------------ */

function SampleTile({ pid, s }: { pid: string; s: SyntheticImage }) {
  const qc = useQueryClient()
  const [show, setShow] = useState<'image' | 'source' | 'actual'>('image')
  const review = useMutation({
    mutationFn: ({ decision, reason }: { decision: 'approve' | 'reject'; reason?: string }) => visionApi.reviewSample(pid, s.id, decision, reason),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['samples', pid, s.batch_id] }),
  })
  const failed = s.checks.filter(c => !c.passed)
  return (
    <figure className={cn('overflow-hidden rounded-lg border bg-surface-2/40', s.status === 'approved' ? 'border-ok/60' : s.status === 'rejected' ? 'border-bad/50 opacity-70' : 'border-border')}>
      <img src={visionApi.sampleUrl(pid, s.id, show)} alt={`${s.defect_category} sample (${show})`} className="aspect-square w-full object-cover" loading="lazy" />
      <figcaption className="space-y-1 p-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-1">
          <Badge tone="info">{s.defect_category}</Badge>
          <Badge tone={s.structural_passed ? 'ok' : 'bad'} title={failed.map(c => `${c.name}: ${c.detail}`).join('\n')}>{s.structural_passed ? 'checks pass' : `${failed.length} check(s) fail`}</Badge>
          {s.gemini_review && <Badge tone={s.gemini_review.matches_category && !s.gemini_review.unintended_changes ? 'ok' : 'warn'} title={s.gemini_review.rationale}>Gemini</Badge>}
        </div>
        <div className="flex gap-1 text-muted">
          {(['image', 'source', 'actual'] as const).map(k => <button key={k} className={cn('rounded px-1.5', show === k && 'bg-brand/15 text-brand')} onClick={() => setShow(k)}>{k === 'actual' ? 'changed px' : k}</button>)}
        </div>
        {s.status === 'candidate' ? (
          <div className="flex gap-1">
            <Button size="sm" className="h-7 flex-1" onClick={() => review.mutate({ decision: 'approve' })}><Check className="h-3 w-3" /></Button>
            <Button size="sm" className="h-7 flex-1" onClick={() => { const r = prompt('Reason for rejection'); if (r) review.mutate({ decision: 'reject', reason: r }) }}><X className="h-3 w-3" /></Button>
          </div>
        ) : <div className="truncate text-muted" title={s.review_reason ?? ''}>{s.status} · {s.reviewed_by}</div>}
      </figcaption>
    </figure>
  )
}

function GenerationPanel({ pid }: { pid: string }) {
  const qc = useQueryClient()
  const { specs } = useVision(pid)
  const batches = useQuery({ queryKey: ['batches', pid], queryFn: () => visionApi.batches(pid), refetchInterval: 4000 })
  const [strategy, setStrategy] = useState<Strategy>('fmea_guided')
  const [perImage, setPerImage] = useState(1)
  const [seed, setSeed] = useState(0)
  const [generator, setGenerator] = useState('auto')
  const [selected, setSelected] = useState<string | null>(null)
  const approvedSpecs = (specs.data ?? []).filter(s => s.status === 'approved')
  const create = useMutation({
    mutationFn: () => visionApi.createBatch(pid, { strategy, spec_ids: approvedSpecs.map(s => s.id), per_image: perImage, seed, generator }),
    onSuccess: b => { setSelected(b.id); qc.invalidateQueries({ queryKey: ['batches', pid] }) },
  })
  const current = batches.data?.find(b => b.id === selected) ?? batches.data?.[0]
  const samples = useQuery({ queryKey: ['samples', pid, current?.id], queryFn: () => visionApi.samples(pid, current!.id), enabled: !!current, refetchInterval: 5000 })
  const policy = useMutation({ mutationFn: () => visionApi.applyPolicy(pid, current!.id), onSuccess: () => qc.invalidateQueries({ queryKey: ['samples', pid, current?.id] }) })
  const shown = (samples.data ?? []).slice(0, 48)
  return (
    <Card>
      <CardHeader title="Synthetic defect generation & quality gate" description="Stage A: deterministic structural checks. Stage B: Gemini multimodal screening (when available). Stage C: your approval. Only approved samples enter datasets." />
      <div className="space-y-3 p-4">
        <div className="flex flex-wrap items-end gap-2 text-xs">
          <label className="text-muted">Strategy<Select className="mt-0.5 w-60" value={strategy} onChange={e => setStrategy(e.target.value as Strategy)}>
            <option value="fmea_guided">FMEA-guided (approved specs + regions)</option>
            <option value="random">Random baseline (no FMEA knowledge)</option>
            <option value="fmea_types_random_location">Ablation: FMEA types, random location</option>
          </Select></label>
          <label className="text-muted">Per image<Input type="number" min={1} max={10} className="mt-0.5 w-20" value={perImage} onChange={e => setPerImage(Number(e.target.value))} /></label>
          <label className="text-muted">Seed<Input type="number" className="mt-0.5 w-20" value={seed} onChange={e => setSeed(Number(e.target.value))} /></label>
          <label className="text-muted">Generator<Select className="mt-0.5 w-52" value={generator} onChange={e => setGenerator(e.target.value)}>
            <option value="auto">Auto (server default)</option>
            <option value="gemini_image">Gemini Image on Vertex AI</option>
            <option value="imagen">Imagen (projects with access)</option>
            <option value="local">Local procedural adapter</option>
          </Select></label>
          <Button variant="primary" loading={create.isPending} disabled={strategy !== 'random' && !approvedSpecs.length} onClick={() => create.mutate()}>
            <Play className="h-4 w-4" /> Generate
          </Button>
        </div>
        <ErrorNote error={create.error ?? policy.error} />
        {batches.data?.length ? (
          <div className="flex flex-wrap gap-1.5">
            {batches.data.map(b => (
              <button key={b.id} onClick={() => setSelected(b.id)} className={cn('rounded-full border px-3 py-1 text-xs', current?.id === b.id ? 'border-brand bg-brand/10 text-brand' : 'border-border text-muted')}>
                {b.strategy} · seed {b.seed} · {b.counts.generated ?? '…'} gen · {b.generator.provider === 'local_rules' ? 'local' : b.generator.provider}
              </button>
            ))}
          </div>
        ) : <p className="text-xs text-subtle">No batches yet.</p>}
        {current && (
          <>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
              <span>{samples.data?.length ?? 0} samples · {samples.data?.filter(s => s.status === 'approved').length ?? 0} approved · {samples.data?.filter(s => s.status === 'rejected').length ?? 0} rejected</span>
              <Button size="sm" loading={policy.isPending} onClick={() => { if (confirm('Approve every remaining candidate that passed the structural checks? This is recorded on each sample as a policy decision, not an individual review.')) policy.mutate() }}>
                <ShieldCheck className="h-3.5 w-3.5" /> Apply policy: structural pass
              </Button>
              {current.generator.provider === 'local_rules' && <Badge tone="warn">Local procedural generator, not Google image generation</Badge>}
            </div>
            {samples.isLoading ? <Spinner /> : (
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-6">
                {shown.map(s => <SampleTile key={s.id} pid={pid} s={s} />)}
              </div>
            )}
            {(samples.data?.length ?? 0) > shown.length && <p className="text-xs text-subtle">Showing the first {shown.length} of {samples.data?.length}.</p>}
          </>
        )}
        <Disclaimer>Synthetic samples are labelled as such everywhere. The intended edit region is not ground truth; training uses the measured changed pixels, or your reviewed annotation.</Disclaimer>
      </div>
    </Card>
  )
}

/* ------------------------------------------------------------------------------------------------ */

export default function StudioPage() {
  const pid = useProjectId()
  const { views, assessments } = useVision(pid)
  const [viewChoice, setViewId] = useState('')
  const viewId = viewChoice || views.data?.[0]?.id || ''
  const candidates = (assessments.data ?? []).filter(a => a.status === 'approved' && a.camera_inspectable !== 'no')
  return (
    <div className="mx-auto max-w-7xl space-y-4">
      <PageHeader eyebrow="OP70 · Defect Studio" title="FMEA-guided synthetic defect studio"
        description="Turn approved, camera-inspectable failure modes into targeted synthetic defect examples on your own normal product images, then screen and approve them." />
      <VisionSetupNote pid={pid} need="images" />
      <ImagesPanel pid={pid} viewId={viewId} setViewId={setViewId} />
      {viewId && <RegionEditor pid={pid} viewId={viewId} candidates={candidates} />}
      <SpecsPanel pid={pid} candidates={candidates} />
      <GenerationPanel pid={pid} />
    </div>
  )
}
