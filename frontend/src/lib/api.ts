import type {
  AgentRun, AnyRecord, AuditEvent, AuditMode, AuditRun, ComponentMapping, ComponentsResponse, CorrectiveAction,
  CorrectiveActionDraft, DocumentInfo, DocumentKind, EvalReport, Finding, FindingView, GraphPayload, Job, Project,
  ProjectSummary, RegistryEntry, RevalidationReport, ReviewStatus, SchemaMappingView, SystemStatus, VisualAssessment,
} from './types'

export const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? ''

export function currentUser(): string {
  try {
    return localStorage.getItem('foundry-user') || 'Quality Engineer'
  } catch {
    return 'Quality Engineer'
  }
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('X-User', currentUser())
  const key = import.meta.env.VITE_API_KEY as string | undefined
  if (key) headers.set('X-API-Key', key)
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  const res = await fetch(`${BASE}/api${path}`, { ...init, headers })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch { /* non-JSON error */ }
    throw new ApiError(res.status, detail || `Request failed (${res.status})`)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

const json = (body: unknown) => JSON.stringify(body)

export const api = {
  status: () => apiRequest<SystemStatus>('/system/status'),
  projects: () => apiRequest<Project[]>('/projects'),
  createProject: (name: string, description = '') =>
    apiRequest<Project>('/projects', { method: 'POST', body: json({ name, description }) }),
  deleteProject: (pid: string) => apiRequest<void>(`/projects/${pid}`, { method: 'DELETE' }),
  samples: () => apiRequest<RegistryEntry[]>('/samples'),
  benchmarks: () => apiRequest<RegistryEntry[]>('/benchmarks'),
  loadRegistry: (kind: 'sample' | 'benchmark', id: string) =>
    apiRequest<Project>(`/${kind === 'sample' ? 'samples' : 'benchmarks'}/${encodeURIComponent(id)}/load`, { method: 'POST' }),
  project: (pid: string) => apiRequest<Project>(`/projects/${pid}`),
  summary: (pid: string) => apiRequest<ProjectSummary>(`/projects/${pid}/summary`),
  events: (pid: string) => apiRequest<AuditEvent[]>(`/projects/${pid}/events`),

  documents: (pid: string) => apiRequest<DocumentInfo[]>(`/projects/${pid}/documents`),
  upload: (pid: string, file: File, kind: DocumentKind | 'auto', revisionOf?: string) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('kind', kind)
    if (revisionOf) fd.append('revision_of', revisionOf)
    return apiRequest<DocumentInfo>(`/projects/${pid}/documents`, { method: 'POST', body: fd })
  },
  uploadRegistryRevision: (pid: string, revisionOf: string) =>
    apiRequest<DocumentInfo>(`/projects/${pid}/registry-revision?revision_of=${encodeURIComponent(revisionOf)}`, { method: 'POST' }),
  document: (pid: string, did: string) => apiRequest<DocumentInfo>(`/projects/${pid}/documents/${did}`),
  schemaMapping: (pid: string, did: string) => apiRequest<SchemaMappingView>(`/projects/${pid}/documents/${did}/schema-mapping`),
  reviewMapping: (pid: string, did: string, decisions: { table: string; column: number; field: string | null }[], remember = true) =>
    apiRequest<DocumentInfo>(`/projects/${pid}/documents/${did}/schema-mapping`, { method: 'PUT', body: json({ decisions, remember }) }),
  jobs: (pid: string, active = false) => apiRequest<Job[]>(`/projects/${pid}/jobs${active ? '?active=true' : ''}`),
  job: (pid: string, jid: string) => apiRequest<Job>(`/projects/${pid}/jobs/${jid}`),
  visualAssessments: (pid: string) => apiRequest<VisualAssessment[]>(`/projects/${pid}/visual-assessments`),
  reviewAssessment: (pid: string, aid: string, body: { decision: 'approve' | 'reject'; camera_inspectable?: string; defect_category?: string; location_text?: string; note?: string }) =>
    apiRequest<VisualAssessment>(`/projects/${pid}/visual-assessments/${aid}/review`, { method: 'POST', body: json(body) }),
  records: (pid: string, did: string) => apiRequest<AnyRecord[]>(`/projects/${pid}/documents/${did}/records`),
  correctRecord: (pid: string, rid: string, field: string, value: string | null) =>
    apiRequest<AnyRecord>(`/projects/${pid}/records/${rid}`, { method: 'PATCH', body: json({ field, value }) }),
  documentFileUrl: (pid: string, did: string) => `${BASE}/api/projects/${pid}/documents/${did}/file`,

  audits: (pid: string) => apiRequest<AuditRun[]>(`/projects/${pid}/audits`),
  runAudit: (pid: string, fmea: string, cp: string, mode: AuditMode = 'hybrid') =>
    apiRequest<AuditRun>(`/projects/${pid}/audits`, {
      method: 'POST', body: json({ fmea_document_id: fmea, control_plan_document_id: cp, mode }),
    }),
  findings: (pid: string, runId: string) => apiRequest<FindingView[]>(`/projects/${pid}/audits/${runId}/findings`),
  finding: (pid: string, fid: string) => apiRequest<FindingView>(`/projects/${pid}/findings/${fid}`),
  reviewFinding: (pid: string, fid: string, status: ReviewStatus, note?: string) =>
    apiRequest<Finding>(`/projects/${pid}/findings/${fid}/review`, { method: 'POST', body: json({ status, note }) }),
  revalidate: (pid: string, baselineRunId: string, revisedDocId: string) =>
    apiRequest<{ run: AuditRun; report: RevalidationReport }>(`/projects/${pid}/revalidations`, {
      method: 'POST', body: json({ baseline_run_id: baselineRunId, revised_control_plan_document_id: revisedDocId }),
    }),
  comparison: (pid: string, runId: string) => apiRequest<RevalidationReport>(`/projects/${pid}/audits/${runId}/comparison`),

  actions: (pid: string) => apiRequest<CorrectiveAction[]>(`/projects/${pid}/actions`),
  createAction: (pid: string, fid: string) =>
    apiRequest<CorrectiveAction>(`/projects/${pid}/findings/${fid}/actions`, { method: 'POST' }),
  editAction: (pid: string, aid: string, draft: CorrectiveActionDraft) =>
    apiRequest<CorrectiveAction>(`/projects/${pid}/actions/${aid}`, { method: 'PATCH', body: json(draft) }),
  decideAction: (pid: string, aid: string, decision: 'approve' | 'reject' | 'clarify', comment?: string) =>
    apiRequest<CorrectiveAction>(`/projects/${pid}/actions/${aid}/decision`, { method: 'POST', body: json({ decision, comment }) }),

  graph: (pid: string, runId?: string, focus?: string, depth = 2) => {
    const q = new URLSearchParams()
    if (runId) q.set('run_id', runId)
    if (focus) { q.set('focus', focus); q.set('depth', String(depth)) }
    return apiRequest<GraphPayload>(`/projects/${pid}/graph?${q}`)
  },

  components: (pid: string) => apiRequest<ComponentsResponse>(`/projects/${pid}/components`),
  mappings: (pid: string) => apiRequest<ComponentMapping[]>(`/projects/${pid}/component-mappings`),
  saveMapping: (pid: string, component_id: string, mesh_name: string, label = '') =>
    apiRequest<ComponentMapping>(`/projects/${pid}/component-mappings`, {
      method: 'PUT', body: json({ component_id, mesh_name, label, status: 'approved' }),
    }),
  proposeMappings: (pid: string) =>
    apiRequest<ComponentMapping[]>(`/projects/${pid}/component-mappings/propose`, { method: 'POST' }),
  approveProposedMappings: (pid: string) =>
    apiRequest<ComponentMapping[]>(`/projects/${pid}/component-mappings/approve-proposed`, { method: 'POST' }),
  deleteMapping: (pid: string, id: string) => apiRequest<void>(`/projects/${pid}/component-mappings/${id}`, { method: 'DELETE' }),
  model: (pid: string) => apiRequest<{ id: string; filename: string } | null>(`/projects/${pid}/model`),
  modelFileUrl: (pid: string) => `${BASE}/api/projects/${pid}/model/file`,
  uploadModel: (pid: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return apiRequest(`/projects/${pid}/model`, { method: 'POST', body: fd })
  },

  agentRuns: (pid: string) => apiRequest<AgentRun[]>(`/projects/${pid}/agent-runs`),
  agentRun: (pid: string, id: string) => apiRequest<AgentRun>(`/projects/${pid}/agent-runs/${id}`),
  startAgentRun: (pid: string, fmea: string, cp: string) =>
    apiRequest<AgentRun>(`/projects/${pid}/agent-runs`, { method: 'POST', body: json({ workflow: 'document_to_findings', fmea_document_id: fmea, control_plan_document_id: cp }) }),
  agentCatalog: () => apiRequest<{ adk_version: string; model: { provider: string; model?: string | null }; workflows: { workflow: string; status: string; agents: string[]; description: string }[] }>('/agents/catalog'),

  evaluationLatest: () => apiRequest<EvalReport | null>('/evaluation/latest'),
  runEvaluation: () => apiRequest<EvalReport>('/evaluation/run', { method: 'POST' }),
}
