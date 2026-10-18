import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bot, CheckCircle2, ChevronDown, ChevronRight, ShieldAlert, XCircle } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ProvenanceTag } from '@/components/domain'
import { Badge, Button, Card, CardHeader, ErrorNote } from '@/components/ui'
import { api } from '@/lib/api'
import type { AgentRun, DocumentInfo } from '@/lib/types'
import { cn, fmtDate } from '@/lib/utils'

const STATUS_TONE = { completed: 'ok', awaiting_review: 'warn', running: 'info', failed: 'bad' } as const

function RunTrace({ pid, run }: { pid: string; run: AgentRun }) {
  const [showCalls, setShowCalls] = useState(false)
  // Tool calls can number thousands on a large FMEA: loaded only when opened.
  const detail = useQuery({ queryKey: ['agent-run', pid, run.id], queryFn: () => api.agentRun(pid, run.id), enabled: showCalls })
  const calls = detail.data?.tool_calls ?? []
  return (
    <div className="space-y-2 px-4 pb-3 text-xs">
      <ol className="flex flex-wrap items-center gap-1">
        {run.steps.map((s, i) => (
          <li key={i} className="flex items-center gap-1">
            {i > 0 && <span className="text-subtle">→</span>}
            <span title={s.detail} className={cn('rounded-full border px-2 py-0.5',
              s.status === 'failed' ? 'border-bad/50 text-bad' : s.kind === 'gate' ? 'border-warn/60 text-warn' : 'border-border text-muted')}>
              {s.node}
            </span>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap gap-2 text-muted">
        <span>{run.tool_call_count} tool calls · {run.rejected_tool_calls} rejected by validation</span>
        <span>{run.llm_calls} model calls</span>
        <span>{run.loop_rounds} review round(s)</span>
        <span>ADK {run.adk_version}</span>
      </div>
      {run.error && <p className="text-bad">{run.error}</p>}
      {run.tool_call_count > 0 && (
        <button className="flex items-center gap-1 text-brand" onClick={() => setShowCalls(s => !s)}>
          {showCalls ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />} Tool calls
        </button>
      )}
      {showCalls && detail.isLoading && <p className="text-subtle">Loading {run.tool_call_count} tool calls…</p>}
      {showCalls && detail.data && (
        <div className="max-h-72 overflow-y-auto rounded-md border border-border">
          <table className="w-full">
            <thead className="sticky top-0 bg-surface-2 text-left text-muted"><tr><th className="px-2 py-1">Agent</th><th>Tool</th><th>Arguments</th><th>Validation</th></tr></thead>
            <tbody className="divide-y divide-border">
              {calls.map((c, i) => (
                <tr key={i} className="align-top">
                  <td className="px-2 py-1 font-mono">{c.agent}</td>
                  <td className="font-mono">{c.tool}</td>
                  <td className="max-w-96 truncate text-muted" title={JSON.stringify(c.args)}>{JSON.stringify(c.args)}</td>
                  <td className="whitespace-nowrap">
                    {c.accepted ? <CheckCircle2 className="inline h-3 w-3 text-ok" /> : <XCircle className="inline h-3 w-3 text-bad" />} {c.reason}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

/** Google ADK multi-agent analysis: documents → evidence-linked findings, with the persisted execution trace. */
export function AgentPanel({ pid, docs }: { pid: string; docs: DocumentInfo[] }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const catalog = useQuery({ queryKey: ['agent-catalog'], queryFn: api.agentCatalog, staleTime: 60_000 })
  const runs = useQuery({
    queryKey: ['agent-runs', pid], queryFn: () => api.agentRuns(pid),
    refetchInterval: q => (q.state.data?.some(r => r.status === 'running') ? 1500 : false),
  })
  const usable = (d: DocumentInfo) => d.status === 'extracted' || d.status === 'mapping_review'
  const fmeas = docs.filter(d => d.kind === 'fmea' && usable(d))
  const cps = docs.filter(d => d.kind === 'control_plan' && usable(d))
  const [open, setOpen] = useState<string | null>(null)
  const start = useMutation({
    mutationFn: () => api.startAgentRun(pid, fmeas[fmeas.length - 1].id, cps[cps.length - 1].id),
    onSuccess: r => {
      setOpen(r.id)
      for (const k of ['agent-runs', 'audits', 'documents', 'summary', 'visual']) qc.invalidateQueries({ queryKey: [k, pid] })
    },
  })
  const model = catalog.data?.model
  return (
    <Card>
      <CardHeader
        title={<span className="flex items-center gap-2"><Bot className="h-4 w-4 text-g-blue" /> Agent analysis (Google ADK)</span>}
        description="ADK workflow: schema mapper → inspectability assessor → relation judge (bounded review loop) → finding explainer. Agents act only through validated tools; deterministic services classify. Unreviewed column mappings stop at a human gate."
        actions={<>
          {model && <Badge tone={model.provider === 'gemini' ? 'brand' : 'warn'}>{model.provider === 'gemini' ? `Gemini: ${model.model}` : 'No Gemini: deterministic nodes'}</Badge>}
          <Button variant="primary" size="sm" disabled={!fmeas.length || !cps.length} loading={start.isPending} onClick={() => start.mutate()}>
            <Bot className="h-3.5 w-3.5" /> Run agent analysis
          </Button>
        </>}
      />
      <ErrorNote error={start.error} />
      <ul className="divide-y divide-border">
        {runs.data?.slice(0, 6).map(r => (
          <li key={r.id}>
            <button className="flex w-full items-center gap-2 px-4 py-2 text-left text-xs hover:bg-surface-2" onClick={() => setOpen(o => (o === r.id ? null : r.id))}>
              {open === r.id ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
              <Badge tone={STATUS_TONE[r.status]}>{r.status.replace('_', ' ')}</Badge>
              <ProvenanceTag p={r.provider} />
              <span className="text-muted">{fmtDate(r.created_at)} · {r.created_by}</span>
              {r.status === 'running' && r.progress && <span className="text-info">{r.progress}</span>}
              {r.status === 'awaiting_review' && <span className="flex items-center gap-1 text-warn"><ShieldAlert className="h-3 w-3" /> engineer review of column mapping required</span>}
              {typeof r.outputs.audit_run_id === 'string' && (
                <span role="link" className="ml-auto text-brand hover:underline" onClick={e => { e.stopPropagation(); navigate(`/p/${pid}/audit?run=${r.outputs.audit_run_id}`) }}>Open findings</span>
              )}
            </button>
            {open === r.id && <RunTrace pid={pid} run={r} />}
          </li>
        ))}
        {!runs.data?.length && <li className="px-4 py-3 text-xs text-subtle">No agent runs yet.</li>}
      </ul>
    </Card>
  )
}
