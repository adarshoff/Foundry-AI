import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Bounds, OrbitControls } from '@react-three/drei'
import { Canvas, useFrame, type ThreeEvent } from '@react-three/fiber'
import { Box, Info, Link2, Upload } from 'lucide-react'
import { Suspense, useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import * as THREE from 'three'
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js'
import { ClassBadge, Disclaimer, SourceLink } from '@/components/domain'
import { Badge, Button, Card, CardHeader, Empty, ErrorNote, PageHeader, Select, Spinner } from '@/components/ui'
import { api, currentUser } from '@/lib/api'
import { useFindings, useLatestRun, useProjectId } from '@/lib/hooks'
import type { ComponentMapping, CoverageClass, FindingView } from '@/lib/types'
import { CLASS_META, cn } from '@/lib/utils'

const WORST: CoverageClass[] = ['no_matching_control', 'potentially_inadequate', 'requires_review', 'documented_coverage']

function cssColor(varName: string): THREE.Color {
  const v = getComputedStyle(document.documentElement).getPropertyValue(varName.replace(/var\((.*)\)/, '$1')).trim()
  return new THREE.Color(v || '#f59e0b')
}

async function loadGlb(url: string): Promise<THREE.Group> {
  const res = await fetch(url, { headers: { 'X-User': currentUser() } })
  if (!res.ok) throw new Error(res.status === 404 ? 'No 3D model uploaded for this project' : `Model download failed (${res.status})`)
  const buf = await res.arrayBuffer()
  const gltf = await new GLTFLoader().parseAsync(buf, '')
  gltf.scene.traverse(o => {
    if ((o as THREE.Mesh).isMesh) {
      const mesh = o as THREE.Mesh
      const base = (mesh.material as THREE.MeshStandardMaterial).clone()
      base.metalness = 0.35
      base.roughness = 0.55
      mesh.userData.base = base
      mesh.material = base.clone()
    }
  })
  return gltf.scene
}

/** Colour per mesh: `tint` for highlighted meshes, dimmed translucency for others when a selection is active. */
function useAppearance(scene: THREE.Group | null, tints: Map<string, THREE.Color>, focusMode: boolean, hovered: string | null) {
  useEffect(() => {
    if (!scene) return
    const tintedMeshes = new Map<THREE.Mesh, THREE.Color>()
    for (const [name, color] of tints) {
      scene.getObjectByName(name)?.traverse(o => { if ((o as THREE.Mesh).isMesh) tintedMeshes.set(o as THREE.Mesh, color) })
    }
    scene.traverse(o => {
      const mesh = o as THREE.Mesh
      if (!mesh.isMesh) return
      const m = (mesh.userData.base as THREE.MeshStandardMaterial).clone()
      const tint = tintedMeshes.get(mesh)
      if (tint) {
        m.color.lerp(tint, 0.65)
        m.emissive = tint.clone()
        m.emissiveIntensity = 0.45
      } else if (focusMode) {
        m.transparent = true
        m.opacity = 0.18
        m.depthWrite = false
      }
      if (hovered && mesh.name === hovered && !tint) {
        m.emissive = new THREE.Color('#94a3b8')
        m.emissiveIntensity = 0.25
      }
      ;(mesh.material as THREE.Material).dispose()
      mesh.material = m
    })
  }, [scene, tints, focusMode, hovered])
}

/** Projects a 3D anchor to screen space every frame and positions a plain DOM label over the canvas. */
function LabelTracker({ anchor, target }: { anchor: THREE.Vector3 | null; target: RefObject<HTMLDivElement | null> }) {
  const v = useMemo(() => new THREE.Vector3(), [])
  useFrame(({ camera, size }) => {
    const el = target.current
    if (!el) return
    if (!anchor) { el.style.display = 'none'; return }
    v.copy(anchor).project(camera)
    el.style.display = v.z < 1 ? 'block' : 'none'
    el.style.transform = `translate(${((v.x + 1) / 2) * size.width}px, ${((1 - v.y) / 2) * size.height}px) translate(-50%, -150%)`
  })
  return null
}

function Scene({ scene, tints, focusMode, labelMesh, labelRef, onPick }: {
  scene: THREE.Group
  tints: Map<string, THREE.Color>
  focusMode: boolean
  labelMesh?: string
  labelRef: RefObject<HTMLDivElement | null>
  onPick: (mesh: string | null) => void
}) {
  const [hovered, setHovered] = useState<string | null>(null)
  useAppearance(scene, tints, focusMode, hovered)
  const anchor = useMemo(() => {
    const obj = labelMesh ? scene.getObjectByName(labelMesh) : undefined
    if (!obj) return null
    scene.updateMatrixWorld(true)
    return new THREE.Box3().setFromObject(obj).getCenter(new THREE.Vector3())
  }, [scene, labelMesh])
  const name = (e: ThreeEvent<PointerEvent | MouseEvent>) => e.object.name || null
  return (
    <>
      <hemisphereLight args={['#ffffff', '#334155', 1.1]} />
      <directionalLight position={[6, 8, 10]} intensity={1.6} />
      <directionalLight position={[-8, -4, -6]} intensity={0.5} />
      <Bounds fit clip observe margin={1.15}>
        <primitive
          object={scene}
          onClick={(e: ThreeEvent<MouseEvent>) => { e.stopPropagation(); onPick(name(e)) }}
          onPointerOver={(e: ThreeEvent<PointerEvent>) => { e.stopPropagation(); setHovered(name(e)); document.body.style.cursor = 'pointer' }}
          onPointerOut={() => { setHovered(null); document.body.style.cursor = '' }}
        />
      </Bounds>
      <LabelTracker anchor={anchor} target={labelRef} />
      <OrbitControls makeDefault enableDamping />
    </>
  )
}

function MappingEditor({ pid, meshNames, mappings }: { pid: string; meshNames: string[]; mappings: ComponentMapping[] }) {
  const qc = useQueryClient()
  const comps = useQuery({ queryKey: ['components', pid], queryFn: () => api.components(pid) })
  const [choice, setChoice] = useState<Record<string, string>>({})
  const save = useMutation({
    mutationFn: ({ component, mesh }: { component: string; mesh: string }) => api.saveMapping(pid, component, mesh),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['mappings', pid] }); qc.invalidateQueries({ queryKey: ['components', pid] }) },
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.deleteMapping(pid, id),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['mappings', pid] }); qc.invalidateQueries({ queryKey: ['components', pid] }) },
  })
  const refresh = () => { qc.invalidateQueries({ queryKey: ['mappings', pid] }); qc.invalidateQueries({ queryKey: ['components', pid] }) }
  const propose = useMutation({ mutationFn: () => api.proposeMappings(pid), onSuccess: refresh })
  const approveAll = useMutation({ mutationFn: () => api.approveProposedMappings(pid), onSuccess: refresh })
  const byComp = new Map(mappings.map(m => [m.component_id, m]))
  const proposed = mappings.filter(m => m.status === 'proposed').length
  return (
    <Card>
      <CardHeader title="Component mapping"
        description="Links between document part numbers and model parts. Foundry proposes them from the model's part names and the documents' wording; nothing is shown in 3D until an engineer approves it."
        actions={<>
          <Button size="sm" loading={propose.isPending} onClick={() => propose.mutate()}>Suggest mappings</Button>
          {proposed > 0 && <Button size="sm" variant="primary" loading={approveAll.isPending} onClick={() => approveAll.mutate()}>Approve all proposed ({proposed})</Button>}
        </>} />
      <ul className="divide-y divide-border">
        {comps.data?.components.map(c => {
          const m = byComp.get(c.component_id)
          return (
            <li key={c.component_id} className="flex flex-wrap items-center gap-2 px-4 py-2 text-sm">
              <span className="w-20 font-mono text-xs">{c.component_id}</span>
              {m ? (
                <>
                  <Badge tone={m.status === 'approved' ? 'ok' : 'warn'}><Link2 className="h-3 w-3" />{m.mesh_name}</Badge>
                  {m.status === 'proposed' ? (
                    <>
                      <span className="min-w-0 flex-1 truncate text-xs text-warn" title={m.label}>{m.label || 'proposed'}</span>
                      <Button size="sm" loading={save.isPending && save.variables?.component === c.component_id}
                        onClick={() => save.mutate({ component: c.component_id, mesh: m.mesh_name })}>Approve</Button>
                      <button className="text-xs text-muted hover:text-bad" onClick={() => remove.mutate(m.id)}>Reject</button>
                    </>
                  ) : (
                    <>
                      <span className="min-w-0 max-w-32 truncate text-xs text-muted" title={`${m.status} by ${m.approved_by ?? '—'}`}>{m.status} · {m.approved_by ?? '—'}</span>
                      <button className="ml-auto text-xs text-muted hover:text-bad" onClick={() => remove.mutate(m.id)}>Unmap</button>
                    </>
                  )}
                </>
              ) : (
                <>
                  <Badge tone="warn">unmapped</Badge>
                  <Select className="ml-auto h-8 w-44 text-xs" value={choice[c.component_id] ?? ''} aria-label={`Mesh for ${c.component_id}`}
                    onChange={e => setChoice(s => ({ ...s, [c.component_id]: e.target.value }))}>
                    <option value="">Select model node…</option>
                    {meshNames.map(n => <option key={n} value={n}>{n}</option>)}
                  </Select>
                  <Button size="sm" disabled={!choice[c.component_id]} loading={save.isPending && save.variables?.component === c.component_id}
                    onClick={() => save.mutate({ component: c.component_id, mesh: choice[c.component_id] })}>Approve</Button>
                </>
              )}
            </li>
          )
        })}
      </ul>
      {!!comps.data?.records_without_component_id && (
        <p className="border-t border-border px-4 py-2 text-xs text-muted">{comps.data.records_without_component_id} FMEA record(s) have no component ID and cannot be shown in 3D.</p>
      )}
      <div className="px-4 pb-3 empty:hidden"><ErrorNote error={save.error ?? remove.error ?? propose.error ?? approveAll.error} /></div>
    </Card>
  )
}

function SelectedPanel({ pid, view, mapping }: { pid: string; view: FindingView; mapping?: ComponentMapping }) {
  const f = view.finding
  const related = f.links.filter(l => l.relation !== 'unrelated')
  return (
    <Card>
      <CardHeader title={<span className="flex items-center gap-2"><span className="font-mono">{f.fmea_key}</span><ClassBadge value={f.classification} short /></span>}
        description={<>Component {f.component_id ?? '—'} · {mapping ? <>model node <code>{mapping.mesh_name}</code></> : <span className="text-warn">not mapped to the model</span>}</>} />
      <div className="space-y-3 p-4 text-sm">
        <p className="font-medium">{view.fmea?.failure_mode}</p>
        <div className="flex flex-wrap gap-2 text-xs"><Badge>S {f.risk.severity ?? '—'}</Badge><Badge>RPN {f.risk.rpn ?? '—'}</Badge><Badge>{view.fmea?.process_step}</Badge></div>
        <div>
          <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Related controls</div>
          {related.length ? (
            <ul className="space-y-1">
              {related.map(l => {
                const c = view.controls[l.control_id]
                return <li key={l.control_id} className="text-xs"><span className="font-mono">{c?.record_id}</span> {c?.characteristic} <Badge tone={l.relation === 'addresses' ? 'ok' : 'warn'}>{l.relation.replace('_', ' ')}</Badge></li>
              })}
            </ul>
          ) : <p className="text-xs text-bad">No related control identified</p>}
        </div>
        <div className="space-y-1">
          <div className="text-xs font-semibold uppercase tracking-wide text-muted">Supporting documents</div>
          {view.fmea && <div><SourceLink projectId={pid} src={view.fmea.source} /></div>}
          {related.map(l => view.controls[l.control_id] && <div key={l.control_id}><SourceLink projectId={pid} src={view.controls[l.control_id].source} /></div>)}
        </div>
        <Link to={`/p/${pid}/audit?run=${f.run_id}&finding=${f.id}`}><Button size="sm">Open full evidence</Button></Link>
        <div className="flex gap-2 rounded-md bg-surface-2 p-2.5 text-xs text-muted">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>Highlighting shows where a <b>documented manufacturing risk</b> applies. It does not indicate a detected physical defect or that this part has failed.</span>
        </div>
      </div>
    </Card>
  )
}

export default function ViewerPage() {
  const pid = useProjectId()
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const { latest } = useLatestRun(pid)
  const runId = params.get('run') ?? latest?.id
  const findings = useFindings(pid, runId)
  const mappingsQ = useQuery({ queryKey: ['mappings', pid], queryFn: () => api.mappings(pid) })
  const modelMeta = useQuery({ queryKey: ['model', pid], queryFn: () => api.model(pid) })
  const modelQ = useQuery({
    queryKey: ['model-scene', pid, modelMeta.data?.id], queryFn: () => loadGlb(api.modelFileUrl(pid)),
    enabled: !!modelMeta.data, staleTime: Infinity,
  })
  const uploadModel = useMutation({
    mutationFn: (file: File) => api.uploadModel(pid, file),
    onSuccess: () => { for (const k of ['model', 'mappings', 'components']) qc.invalidateQueries({ queryKey: [k, pid] }) },
  })
  const scene = modelQ.data ?? null
  const mappings = useMemo(() => (mappingsQ.data ?? []).filter(m => m.status === 'approved'), [mappingsQ.data])
  const meshByComp = useMemo(() => new Map(mappings.map(m => [m.component_id, m])), [mappings])
  const meshNames = useMemo(() => {
    const names: string[] = []
    scene?.traverse(o => { if ((o as THREE.Mesh).isMesh && o.name) names.push(o.name) })
    return names.sort()
  }, [scene])

  const views = useMemo(() => findings.data ?? [], [findings.data])
  const selectedId = params.get('finding')
  const selected = views.find(v => v.finding.id === selectedId)
  const selectedMapping = selected?.finding.component_id ? meshByComp.get(selected.finding.component_id) : undefined
  const [pickedMesh, setPickedMesh] = useState<string | null>(null)
  const labelRef = useRef<HTMLDivElement>(null)

  const tints = useMemo(() => {
    const t = new Map<string, THREE.Color>()
    if (selected) {
      if (selectedMapping) t.set(selectedMapping.mesh_name, cssColor(CLASS_META[selected.finding.classification].color))
      return t
    }
    // Overview: tint each mapped component by its worst coverage class.
    for (const m of mappings) {
      const classes = views.filter(v => v.finding.component_id === m.component_id).map(v => v.finding.classification)
      const worst = WORST.find(c => classes.includes(c))
      if (worst) t.set(m.mesh_name, cssColor(CLASS_META[worst].color))
    }
    return t
  }, [selected, selectedMapping, mappings, views])

  const pickedComponents = pickedMesh ? mappings.filter(m => m.mesh_name === pickedMesh).map(m => m.component_id) : []
  const pickedFindings = views.filter(v => v.finding.component_id && pickedComponents.includes(v.finding.component_id))
  const select = (id: string | null) => { const p = new URLSearchParams(params); if (id) p.set('finding', id); else p.delete('finding'); setParams(p, { replace: true }) }

  return (
    <div className="mx-auto max-w-[110rem]">
      <PageHeader eyebrow="OP50 · Digital twin"
        title="3D risk viewer" description="Select a documented risk to highlight its mapped component. Component locations come only from engineer-approved mappings." />
      <div className="grid gap-4 xl:grid-cols-[20rem_1fr_22rem]">
        <Card className="self-start">
          <CardHeader title="Documented risks" description={!runId ? 'Run an audit first' : runId === latest?.id ? 'Latest audit run' : 'Selected audit run'} />
          {findings.isLoading ? <Spinner /> : (
            <ul className="max-h-[65vh] divide-y divide-border overflow-auto">
              <li>
                <button onClick={() => select(null)} className={cn('w-full px-3 py-2 text-left text-sm hover:bg-surface-2', !selected && 'bg-brand/10 font-medium')}>Risk overview (all components)</button>
              </li>
              {views.map(v => {
                const mapped = !!(v.finding.component_id && meshByComp.get(v.finding.component_id))
                return (
                  <li key={v.finding.id}>
                    <button onClick={() => select(v.finding.id)} className={cn('w-full px-3 py-2 text-left hover:bg-surface-2', v.finding.id === selectedId && 'bg-brand/10')}>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-[11px] text-muted">{v.finding.fmea_key}</span>
                        <ClassBadge value={v.finding.classification} short />
                        {!mapped && <Badge tone="warn">unmapped</Badge>}
                      </div>
                      <div className="mt-0.5 line-clamp-1 text-xs">{v.fmea?.failure_mode}</div>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </Card>

        <div className="space-y-2">
          <Card className="relative h-[34rem] overflow-hidden xl:h-[calc(100vh-11rem)]">
            {modelMeta.isLoading || modelQ.isLoading ? <Spinner label="Loading 3D model…" /> : !modelMeta.data ? (
              <Empty icon={<Box className="h-8 w-8" />} title="No 3D model for this project">
                <label className="mt-2 inline-flex cursor-pointer items-center gap-2 rounded-md border border-border bg-surface-2 px-3 py-1.5 text-sm text-text">
                  <Upload className="h-4 w-4" /> Upload GLB
                  <input type="file" accept=".glb" className="sr-only" onChange={e => e.target.files?.[0] && uploadModel.mutate(e.target.files[0])} />
                </label>
                <div className="mt-2"><ErrorNote error={uploadModel.error} /></div>
              </Empty>
            ) : modelQ.error ? <div className="p-4"><ErrorNote error={modelQ.error} /></div> : scene && (
              <Canvas camera={{ position: [6, 4, 10], fov: 40 }} dpr={[1, 2]} onPointerMissed={() => setPickedMesh(null)}>
                <Suspense fallback={null}>
                  <Scene scene={scene} tints={tints} focusMode={!!selected && !!selectedMapping}
                    labelMesh={selected && selectedMapping ? selectedMapping.mesh_name : undefined} labelRef={labelRef}
                    onPick={setPickedMesh} />
                </Suspense>
              </Canvas>
            )}
            {selected && selectedMapping && (
              <div ref={labelRef} className="pointer-events-none absolute left-0 top-0 hidden whitespace-nowrap rounded-md border border-border bg-surface px-2 py-1 text-xs font-medium text-text shadow-md">
                {selected.finding.component_id} · {CLASS_META[selected.finding.classification].label}
              </div>
            )}
            {selected && !selectedMapping && (
              <div className="absolute inset-x-3 top-3 rounded-md border border-warn/40 bg-warn-bg px-3 py-2 text-sm text-warn">
                Unmapped: component <b>{selected.finding.component_id ?? '(none)'}</b> has no approved model mapping, so it is not highlighted. Add a mapping below.
              </div>
            )}
            {!selected && scene && (
              <div className="absolute bottom-3 left-3 flex flex-wrap gap-1.5 rounded-md bg-surface/90 p-2 text-[11px]">
                {WORST.map(c => <span key={c} className="flex items-center gap-1"><span className="h-2 w-2 rounded-full" style={{ background: CLASS_META[c].color }} />{CLASS_META[c].short}</span>)}
                <span className="text-muted">· worst class per component</span>
              </div>
            )}
          </Card>
          <Disclaimer>Visual comprehension aid, not a digital twin or defect detector; highlights follow engineer-approved component mappings only. Drag to rotate, scroll to zoom, right-drag to pan; click a part to list its documented risks.</Disclaimer>
        </div>

        <div className="space-y-4">
          {selected ? <SelectedPanel pid={pid} view={selected} mapping={selectedMapping} /> : pickedMesh ? (
            <Card>
              <CardHeader title={<>Model node <code>{pickedMesh}</code></>} description={pickedComponents.length ? `Mapped to ${pickedComponents.join(', ')}` : 'No component ID is mapped to this node'} />
              <ul className="divide-y divide-border">
                {pickedFindings.map(v => (
                  <li key={v.finding.id}>
                    <button className="w-full px-4 py-2 text-left text-sm hover:bg-surface-2" onClick={() => select(v.finding.id)}>
                      <span className="mr-2 font-mono text-xs">{v.finding.fmea_key}</span>{v.fmea?.failure_mode} <ClassBadge value={v.finding.classification} short />
                    </button>
                  </li>
                ))}
                {!pickedFindings.length && <li className="px-4 py-3 text-sm text-muted">No documented risks for this node.</li>}
              </ul>
            </Card>
          ) : null}
          {scene && <MappingEditor pid={pid} meshNames={meshNames} mappings={mappingsQ.data ?? []} />}
        </div>
      </div>
    </div>
  )
}
