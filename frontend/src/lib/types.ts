/* TypeScript mirror of backend/app/schemas.py (API contract). */

export type DocumentKind = 'fmea' | 'control_plan'
export type CoverageClass = 'documented_coverage' | 'potentially_inadequate' | 'no_matching_control' | 'requires_review'
export type AuditMode = 'hybrid' | 'keyword_baseline' | 'llm_only'
export type ReviewStatus = 'unreviewed' | 'confirmed' | 'dismissed' | 'needs_info'
export type ActionStatus = 'draft' | 'approved' | 'rejected' | 'clarification_requested'

export interface Provenance {
  provider: 'gemini' | 'local_rules' | 'deterministic' | 'keyword' | 'engineer'
  model?: string | null
  fallback_reason?: string | null
}

export interface SourceRef {
  document_id: string
  document_name: string
  page?: number | null
  table_index?: number | null
  sheet?: string | null
  row?: number | null
  text: string
}

export type ProjectKind = 'user' | 'sample' | 'benchmark'

export interface Project {
  id: string
  name: string
  description: string
  kind: ProjectKind
  source_id?: string | null
  is_demo: boolean
  created_at: string
}

export interface RegistryEntry {
  id: string
  name: string
  description?: string | null
  data_status?: string | null
  product?: string | null
  kind: 'sample' | 'benchmark'
  documents: number
}

export interface ColumnMapping {
  table: string
  column: number
  header: string
  field?: string | null
  method: 'rules' | 'template_memory' | 'gemini' | 'engineer' | 'none'
  confidence: number
  status: 'accepted' | 'needs_review' | 'confirmed' | 'ignored'
  reason: string
  samples: string[]
}

export interface SchemaMappingView {
  document_id: string
  kind: DocumentKind
  status: DocumentInfo['status']
  allowed_fields: string[]
  columns: ColumnMapping[]
  review_reasons: string[]
  confirmed_by?: string | null
}

export interface Job {
  id: string
  project_id: string
  type: string
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  progress: number
  stage: string
  subject_id?: string | null
  result: Record<string, unknown>
  error?: string | null
  created_at: string
  started_at?: string | null
  finished_at?: string | null
}

export interface VisualAssessment {
  id: string
  project_id: string
  document_id: string
  fmea_record_id: string
  fmea_key: string
  camera_inspectable: 'yes' | 'no' | 'uncertain'
  defect_category?: string | null
  location_text?: string | null
  basis: string
  evidence_quote: string
  evidence_verified: boolean
  provenance: Provenance
  status: 'proposed' | 'approved' | 'rejected'
  reviewed_by?: string | null
  reviewed_at?: string | null
  review_note?: string | null
  failure_mode?: string | null
  component_id?: string | null
  process_step?: string | null
}

export interface ExtractionSummary {
  record_count: number
  method: string
  provenance?: Provenance | null
  column_mapping: Record<string, string | null>
  warnings: string[]
  duration_ms: number
  needs_review: boolean
  review_reasons: string[]
}

export interface DocumentInfo {
  id: string
  project_id: string
  kind: DocumentKind
  filename: string
  content_type: string
  size_bytes: number
  sha256: string
  revision: number
  revision_of?: string | null
  status: 'uploaded' | 'processing' | 'extracted' | 'mapping_review' | 'failed'
  error?: string | null
  extraction?: ExtractionSummary | null
  schema_mapping: ColumnMapping[]
  mapping_confirmed_by?: string | null
  job_id?: string | null
  uploaded_at: string
}

interface RecordBase {
  id: string
  project_id: string
  document_id: string
  record_id?: string | null
  process_step?: string | null
  component_id?: string | null
  raw_values: Record<string, string>
  source: SourceRef
  extraction_method: string
  corrected_fields: string[]
}

export interface FMEARecord extends RecordBase {
  failure_mode?: string | null
  failure_effect?: string | null
  potential_cause?: string | null
  severity?: number | null
  occurrence?: number | null
  detection?: number | null
  prevention_controls?: string | null
  detection_controls?: string | null
  recommended_actions?: string | null
  product_id?: string | null
  defect_type?: string | null
  defect_location?: string | null
}

export interface ControlPlanRecord extends RecordBase {
  characteristic?: string | null
  control_method?: string | null
  inspection_type?: string | null
  acceptance_criteria?: string | null
  frequency?: string | null
  responsible_role?: string | null
  reaction_plan?: string | null
  linked_equipment?: string | null
}

export type AnyRecord = FMEARecord | ControlPlanRecord

export interface Issue {
  code: string
  level: 'blocking' | 'warning' | 'info'
  message: string
  field?: string | null
  record_id?: string | null
}

export interface ControlLink {
  control_id: string
  relation: 'addresses' | 'partially_addresses' | 'unrelated'
  control_type: 'prevention' | 'detection' | 'unknown'
  rationale: string
  candidate_score: number
  fmea_quote: string
  control_quote: string
  evidence_verified: boolean
  judged_by: Provenance
}

export interface RiskProfile {
  severity?: number | null
  occurrence?: number | null
  detection?: number | null
  rpn?: number | null
  high_priority: boolean
  basis: string
}

export interface Finding {
  id: string
  project_id: string
  run_id: string
  fmea_record_id: string
  fmea_key: string
  component_id?: string | null
  classification: CoverageClass
  priority_score: number
  risk: RiskProfile
  links: ControlLink[]
  primary_control_id?: string | null
  issues: Issue[]
  explanation: string
  explanation_provenance?: Provenance | null
  next_action: string
  uncertainty: string[]
  review_status: ReviewStatus
  review_note?: string | null
  reviewed_at?: string | null
}

export interface AuditRun {
  id: string
  project_id: string
  fmea_document_id: string
  control_plan_document_id: string
  mode: AuditMode
  provenance: Provenance
  baseline_run_id?: string | null
  status: 'running' | 'completed' | 'failed'
  error?: string | null
  created_at: string
  duration_ms: number
  llm_calls: number
  counts: Record<string, number>
}

export interface CorrectiveActionDraft {
  identified_issue: string
  supporting_evidence: string[]
  potential_impact: string
  proposed_improvement: string
  requires_engineering_confirmation: string[]
  source_references: string[]
}

export interface ReviewEvent {
  action: string
  actor: string
  comment?: string | null
  timestamp: string
}

export interface CorrectiveAction {
  id: string
  project_id: string
  finding_id: string
  feedback_id?: string | null
  run_id: string
  fmea_key: string
  status: ActionStatus
  ai_draft: CorrectiveActionDraft
  current: CorrectiveActionDraft
  provenance: Provenance
  validation: { passed: boolean; unsupported_values: string[]; invalid_references: string[]; notes: string[] }
  history: ReviewEvent[]
  created_at: string
  updated_at: string
}

export interface FindingView {
  finding: Finding
  fmea: FMEARecord | null
  controls: Record<string, ControlPlanRecord>
  action?: CorrectiveAction | null
}

export interface AuditEvent {
  id: string
  project_id: string
  type: string
  message: string
  actor: string
  data: Record<string, unknown>
  timestamp: string
}

export interface ProjectSummary {
  project: Project
  documents: { total: number; fmea: number; control_plan: number; failed: number; processing: number; mapping_review: number }
  visual: { yes: number; no: number; uncertain: number; approved: number }
  runs: number
  latest_run: AuditRun | null
  failure_modes_analyzed: number
  potential_gaps: number
  high_priority_gaps: number
  requiring_review: number
  coverage_pct: number | null
  class_counts: Record<CoverageClass, number>
  actions: Record<ActionStatus, number>
  recent_events: AuditEvent[]
}

export interface ComponentMapping {
  id: string
  project_id: string
  component_id: string
  mesh_name: string
  label: string
  status: 'proposed' | 'approved'
  approved_by?: string | null
  approved_at?: string | null
}

export interface ComponentsResponse {
  run_id: string | null
  components: { component_id: string; mapping: ComponentMapping | null; findings: string[] }[]
  records_without_component_id: number
}

export interface GraphNode {
  id: string
  type: 'component' | 'process_step' | 'failure_mode' | 'cause' | 'control' | 'evidence' | 'action' | 'defect_spec' | 'dataset' | 'model' | 'evaluation'
  label: string
  [key: string]: unknown
}

export interface GraphEdge {
  id: string
  source: string
  target: string
  type: string
  weak?: boolean
  rationale?: string
  judged_by?: string
  primary?: boolean
}

export interface GraphPayload {
  run_id: string | null
  nodes: GraphNode[]
  edges: GraphEdge[]
  stats: Record<string, unknown> & { by_type?: Record<string, number> }
}

export interface RecordChange {
  key: string
  change: 'added' | 'removed' | 'modified' | 'unchanged'
  fields_changed: string[]
  before?: Record<string, string | null> | null
  after?: Record<string, string | null> | null
}

export interface FindingComparison {
  fmea_key: string
  failure_mode?: string | null
  component_id?: string | null
  before_finding_id?: string | null
  after_finding_id?: string | null
  before_class?: CoverageClass | null
  after_class?: CoverageClass | null
  before_control?: Record<string, string | null> | null
  after_control?: Record<string, string | null> | null
  resolved_issues: Issue[]
  remaining_issues: Issue[]
  new_issues: Issue[]
  newly_documented: Record<string, string>
  status: 'resolved' | 'improved' | 'unchanged' | 'regressed' | 'new' | 'removed'
  corrective_action_status?: string | null
  review_status?: string | null
}

export interface RevalidationReport {
  baseline_run_id: string
  run_id: string
  before_counts: Record<string, number>
  after_counts: Record<string, number>
  coverage_before_pct: number
  coverage_after_pct: number
  comparisons: FindingComparison[]
  record_changes: RecordChange[]
  disclaimer: string
}

export interface SystemStatus {
  version: string
  environment: string
  llm: { provider: 'gemini' | 'local_rules' | 'unavailable'; model?: string | null; detail?: string; project?: string }
  storage: { backend: string; bucket?: string | null }
  limits: { max_upload_mb: number; max_model_upload_mb: number }
}

export interface EvalSystem {
  system: string
  mode: string
  provider: string
  model?: string | null
  error?: string
  duration_ms?: number
  llm_calls?: number
  fallback_links?: number
  gap_detection?: { tp: number; fp: number; fn: number; tn: number; precision: number | null; recall: number | null; f1: number | null }
  classification_accuracy?: number | null
  control_links?: { precision: number | null; recall: number | null }
  confusion_matrix?: { labels: string[]; columns: string[]; matrix: number[][] }
  per_item?: { fmea_key: string; scenario: string; expected: string; predicted: string; expected_controls: string[]; predicted_controls: string[] }[]
}

export interface EvalReport {
  generated_at: string
  llm: SystemStatus['llm']
  note: string
  sets: {
    name: string
    label_status: string
    items: number
    extraction: {
      fmea: { file: string; method: string; field_accuracy: number | null; record_recall: number | null; fields_compared: number }
      control_plan: { file: string; method: string; field_accuracy: number | null; record_recall: number | null; fields_compared: number }
      duration_ms: number
    }
    systems: EvalSystem[]
  }[]
}

export interface AgentToolCall {
  agent: string
  tool: string
  args: Record<string, unknown>
  accepted: boolean
  reason: string
  source_refs: string[]
  at: string
}

export interface AgentStep {
  node: string
  kind: 'function' | 'agent' | 'gate'
  status: 'started' | 'completed' | 'skipped' | 'failed'
  detail: string
  at: string
}

export interface AgentRun {
  id: string
  project_id: string
  workflow: string
  status: 'running' | 'completed' | 'awaiting_review' | 'failed'
  inputs: Record<string, unknown>
  provider: Provenance
  adk_version: string
  steps: AgentStep[]
  tool_calls: AgentToolCall[] // empty in run lists; GET /agent-runs/{id} returns them
  tool_call_count: number
  rejected_tool_calls: number
  progress: string
  outputs: Record<string, unknown>
  llm_calls: number
  loop_rounds: number
  error?: string | null
  created_by: string
  created_at: string
  finished_at?: string | null
}
