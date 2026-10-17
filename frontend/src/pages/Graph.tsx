import '@xyflow/react/dist/style.css'
import { useQuery } from '@tanstack/react-query'
import {
  Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Edge, type Node,
  type NodeProps,
} from '@xyflow/react'
import { Network, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ClassBadge, EvidenceQuote, SourceLink } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, PageHeader, Spinner } from '@/components/ui'
import { api } from '@/lib/api'
import { useProjectId } from '@/lib/hooks'
import type { CoverageClass, GraphEdge, GraphNode, SourceRef } from '@/lib/types'
import { CLASS_META, CLASSES, cn } from '@/lib/utils'

const COLUMN: Record<GraphNode['type'], number> = {
  component: 0, process_step: 1, failure_mode: 2, cause: 3, action: 3, control: 4, evidence: 5,
  defect_spec: 3, evaluation: 3, dataset: 4, model: 5,
}
const TYPE_LABEL: Record<GraphNode['type'], string> = {
  component: 'Component', process_step: 'Process step', failure_mode: 'Failure mode', cause: 'Cause',
  control: 'Control', evidence: 'Evidence', action: 'Corrective action',
  defect_spec: 'Defect spec', dataset: 'Dataset', model: 'Inspection model', evaluation: 'Real-defect result',
}
const COL_W = 270
const ROW_H = 78

type NodeData = { node: GraphNode; dim: boolean; selected: boolean; vertical: boolean }

function GraphNodeView({ data }: NodeProps<Node<NodeData>>) {
  const n = data.node
  const cls = n.classification as CoverageClass | undefined
  const accent = n.type === 'failure_mode' && cls ? CLASS_META[cls].color : undefined
  return (
    <div
      className={cn('w-56 rounded-md border bg-surface px-2.5 py-1.5 text-left shadow-sm transition-opacity',
        data.dim && 'opacity-25', data.selected ? 'ring-2 ring-brand' : '', n.type === 'evidence' && 'border-dashed')}
      style={{ borderColor: accent ?? 'var(--border)', borderLeftWidth: accent ? 4 : 1 }}
    >
      <Handle type="target" position={data.vertical ? Position.Top : Position.Left} className="!h-1.5 !w-1.5 !border-0 !bg-subtle" />
      <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wide text-muted">
        {TYPE_LABEL[n.type]}
        {n.type === 'failure_mode' && Boolean(n.gap) && <span className="text-bad">· gap</span>}
        {n.type === 'action' && <span>· {String(n.status).replace('_', ' ')}</span>}
        {n.type === 'evaluation' && n.adequate === false && <span className="text-bad">· below target</span>}
      </div>
      <div className="line-clamp-2 text-xs leading-snug text-text">{n.label}</div>
      <Handle type="source" position={data.vertical ? Position.Bottom : Position.Right} className="!h-1.5 !w-1.5 !border-0 !bg-subtle" />
    </div>
  )
}

const nodeTypes = { foundry: GraphNodeView }

function layout(nodes: GraphNode[], edges: GraphEdge[], vertical = false) {
  // Order failure modes first, then place every other node at the mean row of its neighbours (barycentre).
  const neighbours = new Map<string, string[]>()
  for (const e of edges) {
    neighbours.set(e.source, [...(neighbours.get(e.source) ?? []), e.target])
    neighbours.set(e.target, [...(neighbours.get(e.target) ?? []), e.source])
  }
  const y = new Map<string, number>()
  const fms = nodes.filter(n => n.type === 'failure_mode')
    .sort((a, b) => String(a.key).localeCompare(String(b.key)))
  fms.forEach((n, i) => y.set(n.id, i))
  for (let pass = 0; pass < 3; pass++) {
    for (const n of nodes) {
      if (n.type === 'failure_mode') continue
      const ys = (neighbours.get(n.id) ?? []).map(id => y.get(id)).filter((v): v is number => v !== undefined)
      if (ys.length) y.set(n.id, ys.reduce((a, b) => a + b, 0) / ys.length)
    }
  }
  const positions = new Map<string, { x: number; y: number }>()
  const byCol = new Map<number, GraphNode[]>()
  for (const n of nodes) byCol.set(COLUMN[n.type], [...(byCol.get(COLUMN[n.type]) ?? []), n])
  for (const [col, list] of byCol) {
    // Keep each node near its barycentre while enforcing one row of spacing.
    list.sort((a, b) => (y.get(a.id) ?? 0) - (y.get(b.id) ?? 0))
    let last = -Infinity
    for (const n of list) {
      const row = Math.max(y.get(n.id) ?? 0, last + 1)
      last = row
      // Vertical (focus) mode: layers run top-to-bottom, which suits small subgraphs in a wide panel.
      positions.set(n.id, vertical ? { x: row * (COL_W - 20), y: col * 110 } : { x: col * COL_W, y: row * ROW_H })
    }
  }
  return positions
}

function Detail({ pid, node, onClose }: { pid: string; node: GraphNode; onClose: () => void }) {
  const src = node.source as SourceRef | undefined
  return (
    <Card className="self-start">
      <CardHeader title={TYPE_LABEL[node.type]} actions={<Button size="icon" variant="ghost" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></Button>} />
      <div className="space-y-3 p-4 text-sm">
        <p className="font-medium">{node.label}</p>
        {node.type === 'failure_mode' && (
          <>
            <div className="flex flex-wrap gap-2">
              <ClassBadge value={node.classification as CoverageClass} />
              {node.severity != null && <Badge>S {String(node.severity)}</Badge>}
              {node.rpn != null && <Badge>RPN {String(node.rpn)}</Badge>}
            </div>
            <div className="flex flex-wrap gap-2">
              <Link to={`/p/${pid}/audit?finding=${node.finding_id}`}><Button size="sm">Open finding</Button></Link>
              <Link to={`/p/${pid}/viewer?finding=${node.finding_id}`}><Button size="sm">3D view</Button></Link>
            </div>
          </>
        )}
        {node.type === 'control' && (
          <dl className="space-y-1 text-xs">
            <div><dt className="text-muted">ID</dt><dd>{String(node.key)}</dd></div>
            <div><dt className="text-muted">Method</dt><dd>{String(node.method ?? 'Not documented')}</dd></div>
            <div><dt className="text-muted">Acceptance criteria</dt><dd className={cn(!node.acceptance_criteria && 'text-warn')}>{String(node.acceptance_criteria ?? 'Not documented')}</dd></div>
            <div><dt className="text-muted">Reaction plan</dt><dd className={cn(!node.reaction_plan && 'text-warn')}>{String(node.reaction_plan ?? 'Not documented')}</dd></div>
          </dl>
        )}
        {node.type === 'evidence' && src && (
          <>
            <EvidenceQuote label="Verbatim source">{String(node.text)}</EvidenceQuote>
            <SourceLink projectId={pid} src={src} />
          </>
        )}
        {node.type === 'action' && <Link className="text-brand hover:underline" to={`/p/${pid}/actions?action=${node.action_id}`}>Open corrective action</Link>}
      </div>
    </Card>
  )
}

/** Zooms to the selected node and its direct neighbours (or the whole graph when nothing is selected). */
function FitToSelection({ selected, edges }: { selected: string | null; edges: Edge[] }) {
  const { fitView } = useReactFlow()
  useEffect(() => {
    const t = setTimeout(() => {
      if (!selected) return  // whole-graph fit is handled by ReactFlow's fitView on (re)mount
      const ids = new Set([selected])
      edges.forEach(e => { if (e.source === selected) ids.add(e.target); if (e.target === selected) ids.add(e.source) })
      fitView({ nodes: [...ids].map(id => ({ id })), duration: 400, padding: 0.25, maxZoom: 1.2 })
    }, 50)
    return () => clearTimeout(t)
  }, [selected, edges, fitView])
  return null
}

export default function GraphPage() {
  const pid = useProjectId()
  const [params, setParams] = useSearchParams()
  const focus = params.get('focus') ?? undefined
  const run = params.get('run') ?? undefined
  const { data, isLoading, error } = useQuery({ queryKey: ['graph', pid, run, focus], queryFn: () => api.graph(pid, run, focus, 2) })
  const [classes, setClasses] = useState<Set<CoverageClass>>(new Set(CLASSES))
  const [showEvidence, setShowEvidence] = useState(true)
  const [selected, setSelected] = useState<string | null>(focus ?? null)
  useEffect(() => setSelected(focus ?? null), [focus])
  const focusOn = (id: string | null) => {
    const p = new URLSearchParams()
    if (run) p.set('run', run)
    if (id) p.set('focus', id)
    setParams(p)
  }

  const { nodes, edges, visible } = useMemo(() => {
    if (!data) return { nodes: [] as Node<NodeData>[], edges: [] as Edge[], visible: [] as GraphNode[] }
    // Risk filter: hide failure modes of unselected classes and anything only reachable through them.
    const hiddenFm = new Set(data.nodes.filter(n => n.type === 'failure_mode' && !classes.has(n.classification as CoverageClass)).map(n => n.id))
    let vis = data.nodes.filter(n => !hiddenFm.has(n.id) && (showEvidence || n.type !== 'evidence'))
    const visIds = new Set(vis.map(n => n.id))
    let es = data.edges.filter(e => visIds.has(e.source) && visIds.has(e.target))
    const connected = new Set(es.flatMap(e => [e.source, e.target]))
    vis = vis.filter(n => n.type === 'failure_mode' || connected.has(n.id))
    const keep = new Set(vis.map(n => n.id))
    es = es.filter(e => keep.has(e.source) && keep.has(e.target))

    const adj = new Set<string>()
    const highlighting = !!selected && selected !== focus  // in focus mode the whole subgraph is relevant
    if (highlighting) {
      adj.add(selected)
      es.forEach(e => { if (e.source === selected) adj.add(e.target); if (e.target === selected) adj.add(e.source) })
    }
    const pos = layout(vis, es, !!focus)
    return {
      visible: vis,
      nodes: vis.map(n => ({
        id: n.id, type: 'foundry', position: pos.get(n.id) ?? { x: 0, y: 0 },
        data: { node: n, dim: highlighting && !adj.has(n.id), selected: n.id === selected, vertical: !!focus },
      })),
      edges: es.map(e => {
        const relation = e.type === 'addresses' || e.type === 'partially_addresses'
        const active = !highlighting || e.source === selected || e.target === selected
        const color = e.weak ? 'var(--warn)' : relation ? 'var(--ok)' : 'var(--subtle)'
        return {
          id: e.id, source: e.source, target: e.target,
          label: relation ? e.type.replace('_', ' ') : undefined,
          labelStyle: { fontSize: 10, fill: 'var(--muted)' },
          labelBgStyle: { fill: 'var(--surface)' },
          style: { stroke: color, strokeWidth: relation ? 2 : 1, strokeDasharray: e.weak ? '5 4' : undefined, opacity: active ? 1 : 0.15 },
          markerEnd: { type: MarkerType.ArrowClosed, color, width: 14, height: 14 },
        } satisfies Edge
      }),
    }
  }, [data, classes, showEvidence, selected, focus])

  const selectedNode = visible.find(n => n.id === selected)
  const toggle = (c: CoverageClass) => setClasses(s => { const n = new Set(s); if (n.has(c)) n.delete(c); else n.add(c); return n })

  return (
    <div className="mx-auto flex h-full max-w-[110rem] flex-col">
      <PageHeader
        eyebrow="OP40 · Trace"
        title="Risk-to-control knowledge graph"
        description="Component → process step → failure mode → cause / control → source evidence → corrective action, and failure mode → defect spec → dataset → inspection model → real-defect result. Built with NetworkX from extracted records and audit links only; dashed amber edges are weak or incomplete relationships."
        actions={focus && <Button size="sm" onClick={() => focusOn(null)}>Show full graph</Button>}
      />
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
        <span className="text-muted">Failure modes:</span>
        {CLASSES.map(c => (
          <button key={c} onClick={() => toggle(c)} aria-pressed={classes.has(c)}
            className={cn('rounded-md border px-2 py-1', classes.has(c) ? 'border-border bg-surface text-text' : 'border-transparent text-subtle line-through')}>
            <span className="mr-1 inline-block h-2 w-2 rounded-full" style={{ background: CLASS_META[c].color }} />{CLASS_META[c].short}
          </button>
        ))}
        <label className="ml-2 flex items-center gap-1.5 text-muted"><input type="checkbox" checked={showEvidence} onChange={e => setShowEvidence(e.target.checked)} /> Evidence nodes</label>
        {data?.stats && (
          <span className="ml-auto text-muted">
            {String(data.stats.nodes)} nodes · {String(data.stats.edges)} edges · {String(data.stats.failure_modes_without_controls)} failure modes without controls · {String(data.stats.weak_links)} weak links
          </span>
        )}
      </div>
      {isLoading ? <Spinner /> : error ? <ErrorNote error={error} /> : !data?.nodes.length ? (
        <Card><Empty icon={<Network className="h-8 w-8" />} title="No graph yet">Run an audit to build the knowledge graph.</Empty></Card>
      ) : (
        <div className="grid min-h-[36rem] flex-1 gap-4 lg:grid-cols-[1fr_20rem]">
          <Card className="relative min-h-[36rem] overflow-hidden">
            <ReactFlowProvider>
            <ReactFlow
              key={`${run ?? 'latest'}:${focus ?? 'all'}`}
              fitViewOptions={{ padding: 0.12, maxZoom: 1.1 }}
              nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView minZoom={0.15} maxZoom={1.75}
              nodesDraggable nodesConnectable={false} proOptions={{ hideAttribution: true }}
              onNodeClick={(_, n) => {
                // Failure modes open their NetworkX neighbourhood (server-side ego graph); other nodes highlight in place.
                if ((n.data as NodeData).node.type === 'failure_mode' && n.id !== focus) focusOn(n.id)
                else setSelected(s => (s === n.id ? null : n.id))
              }}
              onPaneClick={() => setSelected(null)}
            >
              <Background gap={24} color="var(--border)" />
              <Controls showInteractive={false} />
              <MiniMap pannable zoomable bgColor="var(--surface-2)" maskColor="color-mix(in srgb, var(--bg) 70%, transparent)"
                style={{ border: '1px solid var(--border)', borderRadius: 8 }} nodeColor={n => {
                const gn = (n.data as NodeData).node
                return gn.type === 'failure_mode' ? CLASS_META[gn.classification as CoverageClass]?.color ?? 'var(--subtle)' : 'var(--border)'
              }} />
              <FitToSelection selected={focus ? null : selected} edges={edges} />
            </ReactFlow>
            </ReactFlowProvider>
          </Card>
          {selectedNode ? <Detail pid={pid} node={selectedNode} onClose={() => setSelected(null)} /> : (
            <Card className="self-start p-4 text-sm text-muted">Select a failure mode to focus on its NetworkX neighbourhood (causes, controls, evidence, corrective action). Select any other node to see its record, evidence and source reference.</Card>
          )}
        </div>
      )}
    </div>
  )
}
