import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FlaskConical, Play } from 'lucide-react'
import { useState } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ClassBadge } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, PageHeader, Select, Spinner, Stat } from '@/components/ui'
import { api } from '@/lib/api'
import type { CoverageClass, EvalReport, EvalSystem } from '@/lib/types'
import { CLASS_META, cn, fmtDate, pct } from '@/lib/utils'

const METRICS = [
  { key: 'precision', label: 'Gap precision', color: 'var(--series-1)' },
  { key: 'recall', label: 'Gap recall', color: 'var(--series-2)' },
  { key: 'accuracy', label: '4-class accuracy', color: 'var(--series-3)' },
] as const

function shortName(s: EvalSystem) {
  return s.system.replace(' (Gemini + deterministic rules)', ' · Gemini').replace(' (local rules adapter)', ' · local').replace(' (Gemini direct classification)', '')
}

function SystemsChart({ systems }: { systems: EvalSystem[] }) {
  const data = systems.filter(s => !s.error).map(s => ({
    name: shortName(s),
    precision: s.gap_detection?.precision ?? 0,
    recall: s.gap_detection?.recall ?? 0,
    accuracy: s.classification_accuracy ?? 0,
  }))
  return (
    <div className="h-64" role="img" aria-label="Gap precision, gap recall and classification accuracy per system; values are listed in the table below">
      <ResponsiveContainer>
        <BarChart data={data} barGap={2} barCategoryGap="24%" margin={{ top: 8, right: 8, left: -12, bottom: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--border)" />
          <XAxis dataKey="name" tick={{ fill: 'var(--muted)', fontSize: 11 }} axisLine={{ stroke: 'var(--border)' }} tickLine={false} />
          <YAxis domain={[0, 1]} tickFormatter={v => `${Math.round(v * 100)}%`} tick={{ fill: 'var(--muted)', fontSize: 11 }} axisLine={false} tickLine={false} />
          <Tooltip
            cursor={{ fill: 'var(--surface-2)' }}
            contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 6, fontSize: 12, color: 'var(--text)' }}
            formatter={(v, name) => [pct(Number(v), 1), name]}
          />
          <Legend wrapperStyle={{ fontSize: 12 }} formatter={value => <span style={{ color: 'var(--muted)' }}>{value}</span>} />
          {METRICS.map(m => <Bar key={m.key} dataKey={m.key} name={m.label} fill={m.color} radius={[4, 4, 0, 0]} maxBarSize={28} />)}
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

function SetReport({ set }: { set: EvalReport['sets'][number] }) {
  const ok = set.systems.filter(s => !s.error)
  const [sys, setSys] = useState(ok[ok.length - 1]?.system ?? '')
  const chosen = ok.find(s => s.system === sys)
  const ex = set.extraction
  return (
    <Card>
      <CardHeader title={set.name} description={`${set.items} labelled failure modes · ${set.label_status}`} />
      <div className="space-y-5 p-4">
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="FMEA extraction accuracy" value={pct(ex.fmea.field_accuracy, 1)} hint={`${ex.fmea.fields_compared} fields · ${ex.fmea.method} · ${ex.fmea.file}`} />
          <Stat label="FMEA record recall" value={pct(ex.fmea.record_recall)} />
          <Stat label="Control-plan extraction accuracy" value={pct(ex.control_plan.field_accuracy, 1)} hint={`${ex.control_plan.fields_compared} fields · ${ex.control_plan.method} · ${ex.control_plan.file}`} />
          <Stat label="Extraction time" value={`${ex.duration_ms} ms`} hint="both documents" />
        </div>

        <SystemsChart systems={set.systems} />

        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-surface-2 text-left text-xs text-muted">
              <tr>
                {['System', 'TP', 'FP', 'FN', 'TN', 'Gap precision', 'Gap recall', 'F1', 'Accuracy', 'Link P / R', 'Time', 'Gemini calls'].map(h => <th key={h} className="px-3 py-2 font-medium whitespace-nowrap">{h}</th>)}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {set.systems.map(s => s.error ? (
                <tr key={s.system}><td className="px-3 py-2">{s.system}</td><td colSpan={11} className="px-3 py-2 text-bad">{s.error}</td></tr>
              ) : (
                <tr key={s.system}>
                  <td className="px-3 py-2 font-medium whitespace-nowrap">{s.system}{!!s.fallback_links && <Badge tone="warn" className="ml-2">{s.fallback_links} fallback links</Badge>}</td>
                  <td className="px-3 py-2 tabular-nums">{s.gap_detection?.tp}</td>
                  <td className="px-3 py-2 tabular-nums">{s.gap_detection?.fp}</td>
                  <td className={cn('px-3 py-2 tabular-nums', s.gap_detection?.fn && 'font-semibold text-bad')}>{s.gap_detection?.fn}</td>
                  <td className="px-3 py-2 tabular-nums">{s.gap_detection?.tn}</td>
                  <td className="px-3 py-2 tabular-nums">{pct(s.gap_detection?.precision, 1)}</td>
                  <td className="px-3 py-2 tabular-nums">{pct(s.gap_detection?.recall, 1)}</td>
                  <td className="px-3 py-2 tabular-nums">{pct(s.gap_detection?.f1, 1)}</td>
                  <td className="px-3 py-2 tabular-nums">{pct(s.classification_accuracy, 1)}</td>
                  <td className="px-3 py-2 tabular-nums whitespace-nowrap">{pct(s.control_links?.precision)} / {pct(s.control_links?.recall)}</td>
                  <td className="px-3 py-2 tabular-nums">{s.duration_ms} ms</td>
                  <td className="px-3 py-2 tabular-nums">{s.llm_calls}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-subtle">Positive = any classification other than documented coverage. A false negative is a labelled gap the system reported as covered — the costliest error for an assurance tool.</p>
        </div>

        {chosen?.per_item && (
          <div>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold">Per-item results</h3>
              <Select className="h-8 w-auto text-xs" value={sys} onChange={e => setSys(e.target.value)} aria-label="System">
                {ok.map(s => <option key={s.system} value={s.system}>{s.system}</option>)}
              </Select>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-muted">
                  <tr><th className="py-1.5 pr-3 font-medium">FM</th><th className="py-1.5 pr-3 font-medium">Scenario</th><th className="py-1.5 pr-3 font-medium">Expected</th><th className="py-1.5 pr-3 font-medium">Predicted</th><th className="py-1.5 font-medium">Controls (expected → linked)</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {chosen.per_item.map(r => (
                    <tr key={r.fmea_key} className={cn(r.expected !== r.predicted && 'bg-bad-bg/40')}>
                      <td className="py-1.5 pr-3 font-mono text-xs">{r.fmea_key}</td>
                      <td className="py-1.5 pr-3 text-xs text-muted">{r.scenario}</td>
                      <td className="py-1.5 pr-3"><ClassBadge value={r.expected as CoverageClass} short /></td>
                      <td className="py-1.5 pr-3">{r.predicted in CLASS_META ? <ClassBadge value={r.predicted as CoverageClass} short /> : r.predicted}</td>
                      <td className="py-1.5 font-mono text-xs">{r.expected_controls.join(', ') || '—'} → {r.predicted_controls.join(', ') || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </Card>
  )
}

export default function EvaluationPage() {
  const qc = useQueryClient()
  const { data, isLoading, error } = useQuery({ queryKey: ['evaluation'], queryFn: api.evaluationLatest })
  const run = useMutation({ mutationFn: api.runEvaluation, onSuccess: r => qc.setQueryData(['evaluation'], r) })
  return (
    <div className="mx-auto max-w-7xl space-y-4">
      <PageHeader
        eyebrow="QA Lab"
        title="Evaluation & audit metrics"
        description="Measured by executing the full pipeline (extraction → audit) on labelled reference sets and comparing the hybrid system with simpler baselines. Nothing on this page is hard-coded."
        actions={<Button variant="primary" loading={run.isPending} onClick={() => run.mutate()}><Play className="h-4 w-4" /> Run evaluation</Button>}
      />
      <ErrorNote error={run.error ?? error} />
      {isLoading ? <Spinner /> : !data ? (
        <Card><Empty icon={<FlaskConical className="h-8 w-8" />} title="No evaluation results yet">Run the evaluation to measure extraction accuracy, gap-detection precision/recall and baseline comparisons.</Empty></Card>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 rounded-md border border-warn/30 bg-warn-bg px-3 py-2 text-sm text-warn">
            <b>Synthetic reference data.</b> {data.note}
          </div>
          <div className="flex flex-wrap gap-2 text-xs text-muted">
            <Badge>Generated {fmtDate(data.generated_at)}</Badge>
            <Badge tone={data.llm.provider === 'gemini' ? 'brand' : 'warn'}>{data.llm.provider === 'gemini' ? `Gemini: ${data.llm.model}` : 'Gemini not configured — Gemini systems not evaluated'}</Badge>
          </div>
          {data.sets.map(s => <SetReport key={s.name} set={s} />)}
        </>
      )}
    </div>
  )
}
