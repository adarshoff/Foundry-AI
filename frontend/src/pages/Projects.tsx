import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Box, Camera, FileSpreadsheet, FileText, FlaskConical, FolderPlus, Network, PlayCircle, RefreshCw, ScanSearch, Sparkles, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { GearMark, Lamp } from '@/components/brand'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Input, Spinner } from '@/components/ui'
import { api } from '@/lib/api'
import { useStatus } from '@/lib/hooks'
import type { Project, RegistryEntry } from '@/lib/types'
import { fmtDate } from '@/lib/utils'

const KIND_BADGE: Record<Project['kind'], { label: string; tone: 'brand' | 'info' | undefined }> = {
  user: { label: 'Engineering project', tone: undefined },
  sample: { label: 'Sample · synthetic', tone: 'brand' },
  benchmark: { label: 'Benchmark · public data', tone: 'info' },
}

/** Sample and benchmark projects: bundled data loaded through the same pipeline as user uploads. */
function RegistryCard({ entries, onLoad, loading }: { entries: RegistryEntry[]; onLoad: (e: RegistryEntry) => void; loading?: string }) {
  if (!entries.length) return null
  return (
    <ul className="space-y-2 p-4">
      {entries.map(e => (
        <li key={e.kind + e.id} className="rounded-lg border border-border bg-surface-2/60 p-3">
          <div className="flex items-start gap-2">
            {e.kind === 'benchmark' ? <FlaskConical className="mt-0.5 h-4 w-4 text-info" /> : <PlayCircle className="mt-0.5 h-4 w-4 text-brand" />}
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium">{e.name}</div>
              <p className="mt-0.5 line-clamp-3 text-xs text-muted">{e.description}</p>
            </div>
            <Button size="sm" variant="primary" loading={loading === e.kind + e.id} onClick={() => onLoad(e)}>Load</Button>
          </div>
        </li>
      ))}
    </ul>
  )
}

/** Animated hero: documents ride the conveyor through a Gemini inspection gantry and come out as findings. */
function HeroLine() {
  const lamps = ['var(--bad)', 'var(--warn)', 'var(--info)', 'var(--ok)']
  return (
    <svg viewBox="0 0 640 220" className="h-auto w-full" role="img" aria-label="Documents moving along an assembly line through an AI inspection station">
      <defs>
        <linearGradient id="beam" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="var(--g-yellow)" stopOpacity="0" />
          <stop offset="0.5" stopColor="var(--g-yellow)" stopOpacity="0.9" />
          <stop offset="1" stopColor="var(--g-yellow)" stopOpacity="0" />
        </linearGradient>
        <clipPath id="belt"><rect x="20" y="150" width="600" height="18" rx="9" /></clipPath>
      </defs>
      {/* gears driving the belt */}
      <g transform="translate(40 168)"><g className="spin-slow"><GearPath r={22} color="var(--g-blue)" /></g></g>
      <g transform="translate(600 168)"><g className="spin-rev"><GearPath r={22} color="var(--g-green)" /></g></g>
      {/* belt */}
      <rect x="20" y="150" width="600" height="18" rx="9" fill="var(--surface-2)" stroke="var(--border)" />
      <g clipPath="url(#belt)">
        <g>
          {Array.from({ length: 46 }, (_, i) => <rect key={i} x={20 + i * 14} y="152" width="2" height="14" fill="var(--border)" />)}
          <animateTransform attributeName="transform" type="translate" from="0 0" to="-14 0" dur="0.9s" repeatCount="indefinite" />
        </g>
      </g>
      {/* gantry */}
      <rect x="282" y="40" width="10" height="112" rx="2" fill="var(--border)" />
      <rect x="370" y="40" width="10" height="112" rx="2" fill="var(--border)" />
      <rect x="270" y="28" width="122" height="26" rx="8" fill="var(--surface)" stroke="var(--g-blue)" strokeWidth="1.5" />
      <text x="331" y="45" textAnchor="middle" fontFamily="Roboto Mono, monospace" fontSize="10" fill="var(--text)">GEMINI · INSPECT</text>
      <rect x="292" y="58" width="78" height="4" rx="2" fill="url(#beam)" className="scan" />
      {/* documents travelling in */}
      {[0, 1, 2].map(i => (
        <g key={i}>
          <g>
            <rect x="0" y="0" width="34" height="42" rx="4" fill="var(--surface)" stroke="var(--border)" />
            <rect x="6" y="8" width="22" height="3" rx="1.5" fill={i % 2 ? 'var(--g-green)' : 'var(--g-blue)'} />
            {[16, 22, 28, 34].map(y => <rect key={y} x="6" y={y} width={y === 34 ? 14 : 22} height="2" rx="1" fill="var(--border)" />)}
            <animateTransform attributeName="transform" type="translate" values="40 106; 300 106" dur="6s" begin={`${-i * 2}s`} repeatCount="indefinite" />
            <animate attributeName="opacity" values="0;1;1;0" keyTimes="0;0.1;0.85;1" dur="6s" begin={`${-i * 2}s`} repeatCount="indefinite" />
          </g>
        </g>
      ))}
      {/* findings coming out */}
      {lamps.map((c, i) => (
        <g key={c}>
          <circle r="7" fill={c}>
            <animateTransform attributeName="transform" type="translate" values="360 140; 585 140" dur="6s" begin={`${-i * 1.5}s`} repeatCount="indefinite" />
            <animate attributeName="opacity" values="0;1;1;0" keyTimes="0;0.1;0.85;1" dur="6s" begin={`${-i * 1.5}s`} repeatCount="indefinite" />
          </circle>
        </g>
      ))}
      {/* labels */}
      <text x="70" y="200" fontFamily="Roboto Mono, monospace" fontSize="10" fill="var(--muted)">FMEA + CONTROL PLAN</text>
      <text x="520" y="200" textAnchor="end" fontFamily="Roboto Mono, monospace" fontSize="10" fill="var(--muted)">EVIDENCE-LINKED FINDINGS</text>
    </svg>
  )
}

function GearPath({ r, color }: { r: number; color: string }) {
  const teeth = 10
  const pts: string[] = []
  for (let i = 0; i < teeth * 2; i++) {
    const a = (i * Math.PI) / teeth
    const rr = i % 2 ? r * 0.78 : r
    pts.push(`${rr * Math.cos(a)},${rr * Math.sin(a)}`)
  }
  return (
    <>
      <polygon points={pts.join(' ')} fill="none" stroke={color} strokeWidth="2.5" strokeLinejoin="round" />
      <circle r={r * 0.3} fill="none" stroke={color} strokeWidth="2.5" />
    </>
  )
}

const FLOW = [
  { icon: ScanSearch, title: 'Detect', text: 'Gemini reads FMEAs and control plans; rules check every control for limits, frequency and reaction plans.', color: 'var(--g-blue)' },
  { icon: Network, title: 'Trace', text: 'Each finding links failure mode → control → verbatim source row in a NetworkX knowledge graph.', color: 'var(--g-red)' },
  { icon: Camera, title: 'Inspect', text: 'Camera-inspectable failure modes become defect specifications, synthetic training data and measured inspection models.', color: 'var(--g-yellow)' },
  { icon: RefreshCw, title: 'Revalidate', text: 'Approve corrective actions, upload the revised plan, and check which documentation gaps are closed.', color: 'var(--g-green)' },
]

export default function ProjectsPage() {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { data: status } = useStatus()
  const { data, isLoading, error } = useQuery({ queryKey: ['projects'], queryFn: api.projects })
  const [name, setName] = useState('')

  const samples = useQuery({ queryKey: ['samples'], queryFn: api.samples })
  const benchmarks = useQuery({ queryKey: ['benchmarks'], queryFn: api.benchmarks })
  const [loadingEntry, setLoadingEntry] = useState<string>()
  const load = useMutation({
    mutationFn: (e: RegistryEntry) => { setLoadingEntry(e.kind + e.id); return api.loadRegistry(e.kind, e.id) },
    onSuccess: p => { qc.invalidateQueries({ queryKey: ['projects'] }); navigate(`/p/${p.id}`) },
    onSettled: () => setLoadingEntry(undefined),
  })
  const create = useMutation({
    mutationFn: () => api.createProject(name),
    onSuccess: p => { qc.invalidateQueries({ queryKey: ['projects'] }); navigate(`/p/${p.id}/documents`) },
  })
  const remove = useMutation({ mutationFn: api.deleteProject, onSuccess: () => qc.invalidateQueries({ queryKey: ['projects'] }) })

  return (
    <div className="space-y-6">
      <section className="panel panel-ticks fade-in grid items-center gap-6 overflow-hidden p-6 lg:grid-cols-[1.05fr_1fr] lg:p-10">
        <div>
          <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.2em] text-muted">
            <Sparkles className="h-3.5 w-3.5 text-g-yellow" /> Gemini on Vertex AI · Google Cloud
          </div>
          <h1 className="font-display mt-3 text-4xl font-semibold leading-[1.05] sm:text-5xl">
            Every risk on the line,<br />
            <span className="text-brand">matched to a control.</span>
          </h1>
          <p className="mt-4 max-w-xl text-base text-muted">
            Foundry reads your own FMEA and control-plan templates, flags failure modes whose controls lack limits,
            frequencies or reaction plans, turns camera-inspectable failure modes into targeted defect data and
            measured inspection models, and traces every result back to its source row.
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <a href="#new"><Button variant="primary"><FolderPlus className="h-4 w-4" /> Start a new project</Button></a>
            <a href="#samples"><Button><PlayCircle className="h-4 w-4" /> Explore a sample</Button></a>
          </div>
          <div className="mt-3"><ErrorNote error={load.error} /></div>
          <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[10px] uppercase tracking-wider text-subtle">
            <span className="flex items-center gap-1.5"><Lamp color={status?.llm.provider === 'gemini' ? 'var(--ok)' : 'var(--warn)'} size={6} />
              {status?.llm.provider === 'gemini' ? `AI engine: ${status.llm.model}` : 'AI engine: local rules adapter'}</span>
            <span>Storage: {status?.storage.backend ?? '—'}</span>
            <span>Sample data is synthetic</span>
          </div>
        </div>
        <HeroLine />
      </section>

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {FLOW.map(({ icon: Icon, title, text, color }, i) => (
          <Card key={title} className="fade-in p-4" style={{ animationDelay: `${i * 70}ms` }}>
            <div className="flex items-center gap-2">
              <span className="grid h-8 w-8 place-items-center rounded-lg" style={{ background: `color-mix(in srgb, ${color} 16%, transparent)`, color }}><Icon className="h-4 w-4" /></span>
              <span className="font-mono text-[10px] text-subtle">0{i + 1}</span>
              <span className="font-semibold">{title}</span>
            </div>
            <p className="mt-2 text-sm text-muted">{text}</p>
          </Card>
        ))}
      </section>

      <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
        <Card id="new" className="self-start">
          <CardHeader title="Start a new project" description="Create a project, then upload your FMEA and control plan (PDF or Excel, any table layout)." />
          <form className="space-y-3 p-4" onSubmit={e => { e.preventDefault(); if (name.trim()) create.mutate() }}>
            <Input placeholder="e.g. Rear axle, Line 2" value={name} onChange={e => setName(e.target.value)} aria-label="Project name" />
            <Button type="submit" variant="primary" className="w-full" loading={create.isPending} disabled={!name.trim()}>Create project</Button>
            <ErrorNote error={create.error} />
            <div className="flex items-center gap-3 pt-1 text-xs text-muted">
              <FileSpreadsheet className="h-4 w-4 text-g-green" /> .xlsx
              <FileText className="h-4 w-4 text-g-red" /> .pdf
              <Box className="h-4 w-4 text-g-blue" /> .glb (3D)
            </div>
          </form>
        </Card>
        <Card id="samples" className="self-start lg:col-start-1">
          <CardHeader title="Samples & benchmarks" description="Samples are synthetic demonstration projects. Benchmarks use public real-defect datasets for controlled evaluation. Both load through the normal upload pipeline." />
          <RegistryCard entries={[...(samples.data ?? []), ...(benchmarks.data ?? [])]} onLoad={e => load.mutate(e)} loading={loadingEntry} />
        </Card>

        <Card className="lg:col-start-2 lg:row-span-2 lg:row-start-1">
          <CardHeader title="Projects" description="Projects on this instance" />
          {isLoading ? <Spinner /> : error ? <div className="p-4"><ErrorNote error={error} /></div> : !data?.length ? (
            <Empty title="No projects yet">Create a project or load a sample.</Empty>
          ) : (
            <ul className="grid gap-3 p-4 md:grid-cols-2">
              {data.map((p, i) => (
                <li key={p.id} className="group relative rounded-xl border border-border bg-surface-2/60 p-4 transition-colors hover:border-brand/50">
                  <div className="flex items-start justify-between gap-2">
                    <span className="font-mono text-[10px] tracking-wider text-subtle">WO-{String(data.length - i).padStart(4, '0')}</span>
                    <button className="rounded-full p-1 text-subtle opacity-0 transition-opacity hover:text-bad group-hover:opacity-100 focus:opacity-100"
                      aria-label={`Delete ${p.name}`} onClick={() => { if (confirm(`Delete project "${p.name}" and all of its data?`)) remove.mutate(p.id) }}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <Link to={`/p/${p.id}`} className="mt-1 block font-semibold text-text after:absolute after:inset-0 after:content-['']">{p.name}</Link>
                  <p className="mt-1 line-clamp-2 text-xs text-muted">{p.description || 'No description'}</p>
                  <div className="mt-3 flex items-center gap-2 text-xs text-subtle">
                    <Badge tone={KIND_BADGE[p.kind ?? 'user'].tone}>{KIND_BADGE[p.kind ?? 'user'].label}</Badge>
                    <span>{fmtDate(p.created_at)}</span>
                    <ArrowRight className="ml-auto h-4 w-4 text-brand transition-transform group-hover:translate-x-1" />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <div className="flex items-center justify-center gap-2 pb-2 text-xs text-subtle"><GearMark size={16} /> Foundry AI 3.0: decision support for quality engineers. Not a safety certification or a qualified production inspection system.</div>
    </div>
  )
}
