import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Factory, History, Play, ScanSearch } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ClassLamp, ClassLegend, CoverageRing, Lamp } from '@/components/brand'
import { ProvenanceTag } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, Spinner, Stat } from '@/components/ui'
import { api } from '@/lib/api'
import { useFindings, useProjectId } from '@/lib/hooks'
import type { CoverageClass, FindingView } from '@/lib/types'
import { CHECK_COLUMNS, CHECK_META, CLASS_META, CLASSES, cn, coverageChecks, fmtDate, stepOrder } from '@/lib/utils'

const PART_COLORS = ['var(--g-blue)', 'var(--g-red)', 'var(--g-yellow)', 'var(--g-green)']

function worst(views: FindingView[]): CoverageClass {
  return [...CLASSES].sort((a, b) => CLASS_META[a].rank - CLASS_META[b].rank)
    .find(c => views.some(v => v.finding.classification === c)) ?? 'documented_coverage'
}

/** Process steps as machine stations on a line, each with andon lamps for its failure modes. */
function ProductionLine({ pid, views }: { pid: string; views: FindingView[] }) {
  const navigate = useNavigate()
  const [hover, setHover] = useState<string | null>(null)
  const stations = useMemo(() => {
    const groups = new Map<string, FindingView[]>()
    for (const v of views) {
      const step = v.fmea?.process_step ?? 'Unassigned step'
      groups.set(step, [...(groups.get(step) ?? []), v])
    }
    return [...groups.entries()].sort((a, b) => stepOrder(a[0]) - stepOrder(b[0]))
  }, [views])
  const hovered = views.find(v => v.finding.id === hover)

  return (
    <div className="relative">
      <div className="overflow-x-auto pb-2">
        <div className="relative flex min-w-max gap-3 px-1 pt-1">
          {stations.map(([step, list]) => {
            const w = worst(list)
            const code = step.match(/^(OP\s*\d+)/i)?.[1] ?? '—'
            const name = step.replace(/^(OP\s*\d+)\s*/i, '')
            const comps = [...new Set(list.map(v => v.finding.component_id).filter(Boolean))]
            return (
              <div key={step} className="w-48 shrink-0">
                {/* machine */}
                <div className="relative rounded-xl border bg-surface-2/80 p-3" style={{ borderColor: `color-mix(in srgb, ${CLASS_META[w].color} 45%, var(--border))` }}>
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs font-bold tracking-wider text-text">{code}</span>
                    <ClassLamp value={w} pulse={w === 'no_matching_control'} size={9} />
                  </div>
                  <div className="mt-0.5 line-clamp-2 min-h-8 text-xs leading-tight text-muted">{name}</div>
                  <ul className="mt-2.5 space-y-1">
                    {list.map(v => (
                      <li key={v.finding.id}>
                        <button
                          onMouseEnter={() => setHover(v.finding.id)} onMouseLeave={() => setHover(null)}
                          onFocus={() => setHover(v.finding.id)} onBlur={() => setHover(null)}
                          onClick={() => navigate(`/p/${pid}/audit?run=${v.finding.run_id}&finding=${v.finding.id}`)}
                          className="flex w-full items-center gap-2 rounded-md px-1.5 py-1 text-left hover:bg-surface"
                          aria-label={`${v.finding.fmea_key}: ${v.fmea?.failure_mode} — ${CLASS_META[v.finding.classification].label}`}
                        >
                          <ClassLamp value={v.finding.classification} pulse={v.finding.classification === 'no_matching_control'} size={8} />
                          <span className="font-mono text-[11px] text-text">{v.finding.fmea_key}</span>
                          {v.finding.risk.high_priority && <span className="ml-auto font-mono text-[9px] font-bold text-bad">HIGH</span>}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
                {/* legs + component tags */}
                <div className="mx-6 flex h-3 justify-between" aria-hidden><span className="w-1 bg-border" /><span className="w-1 bg-border" /></div>
                <div className="flex flex-wrap justify-center gap-1">
                  {comps.map(c => <span key={c} className="rounded-full border border-border px-1.5 font-mono text-[10px] text-subtle">{c}</span>)}
                </div>
              </div>
            )
          })}
        </div>
        {/* conveyor with travelling parts */}
        <div className="relative mx-1 mt-2 h-4 overflow-hidden rounded-full border border-border bg-surface-2" style={{ containerType: 'inline-size' }} aria-hidden>
          <div className="conveyor absolute inset-0 opacity-70" />
          {PART_COLORS.map((c, i) => (
            <span key={c} className="travel absolute top-0.5 h-2.5 w-4 rounded-sm" style={{ background: c, animationDelay: `${-i * 2.25}s` }} />
          ))}
        </div>
      </div>
      <div className="mt-3 min-h-10 rounded-lg border border-dashed border-border px-3 py-2 text-sm" aria-live="polite">
        {hovered ? (
          <span className="flex flex-wrap items-center gap-2">
            <ClassLamp value={hovered.finding.classification} />
            <b className="font-mono">{hovered.finding.fmea_key}</b>
            <span>{hovered.fmea?.failure_mode}</span>
            <Badge tone={CLASS_META[hovered.finding.classification].tone}>{CLASS_META[hovered.finding.classification].label}</Badge>
            <span className="text-xs text-muted">S{hovered.finding.risk.severity ?? '—'} · RPN {hovered.finding.risk.rpn ?? '—'}</span>
          </span>
        ) : <span className="text-muted">Hover an andon lamp to preview a failure mode; click to open its evidence in the inspection bay.</span>}
      </div>
    </div>
  )
}

/** Failure modes × required control elements. */
function CoverageMatrix({ pid, views }: { pid: string; views: FindingView[] }) {
  const navigate = useNavigate()
  const rows = [...views].sort((a, b) => stepOrder(a.fmea?.process_step) - stepOrder(b.fmea?.process_step))
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left">
            <th className="px-3 py-2 font-mono text-[10px] font-medium uppercase tracking-wider text-muted">Failure mode</th>
            {CHECK_COLUMNS.map(c => <th key={c.key} className="px-2 py-2 text-center font-mono text-[10px] font-medium uppercase tracking-wider text-muted">{c.label}</th>)}
            <th className="px-3 py-2 font-mono text-[10px] font-medium uppercase tracking-wider text-muted">Result</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(v => (
            <tr key={v.finding.id} onClick={() => navigate(`/p/${pid}/audit?run=${v.finding.run_id}&finding=${v.finding.id}`)}
              className="cursor-pointer border-t border-border/60 hover:bg-surface-2">
              <td className="max-w-72 px-3 py-2">
                <span className="mr-2 whitespace-nowrap font-mono text-xs text-muted">{v.finding.fmea_key}</span>
                <span className="truncate">{v.fmea?.failure_mode}</span>
              </td>
              {coverageChecks(v.finding).map(c => (
                <td key={c.key} className="px-2 py-2 text-center" title={`${c.label}: ${CHECK_META[c.state].label}`}>
                  <span className="inline-block h-3 w-6 rounded-sm" style={{ background: c.state === 'na' ? 'transparent' : CHECK_META[c.state].color, border: c.state === 'na' ? '1px dashed var(--border)' : undefined, opacity: c.state === 'ok' ? 0.75 : 1 }} />
                </td>
              ))}
              <td className="px-3 py-2"><span className="flex items-center gap-2 whitespace-nowrap text-xs"><ClassLamp value={v.finding.classification} size={8} />{CLASS_META[v.finding.classification].short}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-3 flex flex-wrap gap-4 px-3 text-xs text-muted">
        {(['ok', 'partial', 'missing', 'na'] as const).map(s => (
          <span key={s} className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-5 rounded-sm" style={{ background: s === 'na' ? 'transparent' : CHECK_META[s].color, border: s === 'na' ? '1px dashed var(--border)' : undefined }} />
            {CHECK_META[s].label}
          </span>
        ))}
      </div>
    </div>
  )
}

export default function Dashboard() {
  const pid = useProjectId()
  const navigate = useNavigate()
  const { data: s, isLoading, error } = useQuery({ queryKey: ['summary', pid], queryFn: () => api.summary(pid) })
  const latestRun = s?.latest_run
  const findings = useFindings(pid, latestRun?.id)

  if (isLoading) return <Spinner />
  if (error || !s) return <ErrorNote error={error} />
  const views = findings.data ?? []
  const actionsTotal = Object.values(s.actions).reduce((a, b) => a + b, 0)
  const toClass = (c: CoverageClass) => navigate(`/p/${pid}/audit?class=${c}`)

  return (
    <div className="space-y-5">
      <div className="fade-in flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.2em] text-muted">
            <Factory className="h-3.5 w-3.5" /> OP10 · Control room
            {latestRun && <span className="flex items-center gap-1.5 text-ok"><Lamp color="var(--ok)" size={6} pulse /> line audited {fmtDate(latestRun.created_at)}</span>}
          </div>
          <h1 className="font-display mt-1 text-3xl font-semibold sm:text-4xl">{s.project.name}</h1>
          <p className="mt-1 max-w-3xl text-sm text-muted">{s.project.description}{s.project.kind === "sample" && <Badge className="ml-2" tone="brand">Synthetic sample data</Badge>}{s.project.kind === "benchmark" && <Badge className="ml-2" tone="info">Benchmark · public dataset</Badge>}</p>
        </div>
        <div className="flex gap-2">
          <Link to={`/p/${pid}/documents`}><Button><Play className="h-4 w-4" /> Run audit</Button></Link>
          <Link to={`/p/${pid}/audit`}><Button variant="primary"><ScanSearch className="h-4 w-4" /> Open inspection bay</Button></Link>
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,26rem)_1fr]">
        <Card className="panel-ticks">
          <CardHeader title="Line health" description="Share of failure modes with documented control coverage" actions={latestRun && <ProvenanceTag p={latestRun.provenance} />} />
          {!s.failure_modes_analyzed ? <Empty title="No audit has run on this line yet">Upload an FMEA and a control plan at OP20 Intake.</Empty> : (
            <div className="flex flex-col items-center gap-4 p-4 sm:flex-row">
              <CoverageRing counts={s.class_counts} total={s.failure_modes_analyzed} onSelect={toClass} />
              <div className="w-full flex-1"><ClassLegend counts={s.class_counts} onSelect={toClass} /></div>
            </div>
          )}
        </Card>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
          <Stat label="Failure modes" value={s.failure_modes_analyzed} hint={`${s.documents.fmea} FMEA · ${s.documents.control_plan} control plan`} meter={s.failure_modes_analyzed ? 1 : 0} />
          <Stat label="Control gaps" value={s.potential_gaps} tone={s.potential_gaps ? 'bad' : 'ok'} hint={`${s.high_priority_gaps} on high-risk failure modes`} meter={s.failure_modes_analyzed ? s.potential_gaps / s.failure_modes_analyzed : 0} />
          <Stat label="Awaiting review" value={s.requiring_review} tone={s.requiring_review ? 'warn' : 'ok'} hint="engineer sign-off pending" meter={s.potential_gaps ? s.requiring_review / s.potential_gaps : 0} />
          <Stat label="Documented coverage" value={s.coverage_pct == null ? '—' : `${s.coverage_pct}%`} tone="ok" hint={`${s.runs} audit run${s.runs === 1 ? '' : 's'}`} meter={(s.coverage_pct ?? 0) / 100} />
          <Stat label="Corrective actions" value={actionsTotal} tone="info" hint={`${s.actions.approved} approved · ${s.actions.draft} draft`} meter={actionsTotal ? s.actions.approved / actionsTotal : 0} />
          <Stat label="Documents" value={s.documents.total} hint={s.documents.failed ? `${s.documents.failed} failed extraction` : 'all extracted'} meter={s.documents.total ? (s.documents.total - s.documents.failed) / s.documents.total : 0} />
        </div>
      </div>

      <Card>
        <CardHeader title="Production line risk map" description="Each machine is a process step from the FMEA; each andon lamp is one failure mode, coloured by control coverage" />
        <div className="p-4">
          {findings.isLoading ? <Spinner /> : views.length ? <ProductionLine pid={pid} views={views} /> : <Empty title="Run an audit to light up the line" />}
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-[1fr_24rem]">
        <Card>
          <CardHeader title="Control coverage matrix" description="Which control elements are documented for each failure mode (governing control-plan item)"
            actions={<Link to={`/p/${pid}/audit`} className="flex items-center gap-1 text-xs text-brand hover:underline">Inspection bay <ArrowRight className="h-3 w-3" /></Link>} />
          <div className="py-2">{views.length ? <CoverageMatrix pid={pid} views={views} /> : <Empty title="No findings yet" />}</div>
        </Card>
        <Card>
          <CardHeader title="Shift log" description="Uploads, audits, reviews and approvals" actions={<History className="h-4 w-4 text-muted" />} />
          {!s.recent_events.length ? <Empty title="No activity yet" /> : (
            <ol className="relative max-h-[30rem] space-y-3 overflow-auto p-4 before:absolute before:inset-y-4 before:left-[22px] before:w-px before:bg-border">
              {s.recent_events.map(e => (
                <li key={e.id} className="relative flex gap-3 pl-0.5">
                  <span className={cn('relative z-10 mt-1 h-3 w-3 shrink-0 rounded-full border-2 border-surface',
                    e.type.startsWith('audit') || e.type.startsWith('revalidation') ? 'bg-g-blue' : e.type.startsWith('action') ? 'bg-g-yellow' : e.type.startsWith('document') ? 'bg-g-green' : 'bg-subtle')} />
                  <div className="min-w-0 text-sm">
                    <div>{e.message}</div>
                    <div className="mt-0.5 font-mono text-[10px] text-subtle">{fmtDate(e.timestamp)} · {e.actor}</div>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </Card>
      </div>
    </div>
  )
}
