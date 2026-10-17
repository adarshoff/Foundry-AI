/* TypeScript mirror of the Engine B (visual inspection) schemas and API client. */
import { apiRequest, BASE } from './api'
import type { CorrectiveAction, Provenance } from './types'

export type Strategy = 'fmea_guided' | 'random' | 'fmea_types_random_location'
export type Approach = 'normal_only' | Strategy

export interface ImageView { id: string; project_id: string; name: string; description: string; created_at: string }

export interface ImageAsset {
  id: string; project_id: string; view_id: string; filename: string; width: number; height: number
  role: 'normal' | 'real_defect' | 'inspection'; split?: 'train' | 'val' | 'test' | null
  group_id?: string | null; defect_label?: string | null; gt_mask_uri?: string | null
  origin: 'upload' | 'benchmark'; read_only: boolean; uploaded_at: string
}

export interface ImageRegion {
  id: string; project_id: string; view_id: string; name: string; polygon: [number, number][]
  restrict_to_foreground: boolean; fmea_record_ids: string[]; component_id?: string | null
  status: 'proposed' | 'approved'; approved_by?: string | null; note: string
}

export interface DefectVariation {
  size_min: number; size_max: number; width_min: number; width_max: number
  intensity_min: number; intensity_max: number; count_min: number; count_max: number
}

export interface DefectSpec {
  id: string; project_id: string; fmea_record_id: string; fmea_key: string; assessment_id?: string | null
  defect_category: string; component_id?: string | null; description: string; material?: string | null
  region_id?: string | null; appearance: string; variation: DefectVariation; constraints: string[]
  source_quote: string; provenance: Provenance; status: 'draft' | 'approved' | 'rejected'
  approved_by?: string | null; created_at: string
}

export interface QualityCheck { name: string; passed: boolean; value?: number | null; threshold?: number | null; detail: string }

export interface SyntheticImage {
  id: string; batch_id: string; strategy: Strategy; spec_id?: string | null; fmea_record_id?: string | null
  defect_category: string; base_image_id: string; generator: Provenance; params: Record<string, unknown>
  seed: number; checks: QualityCheck[]; structural_passed?: boolean | null
  gemini_review?: { matches_category: boolean; in_intended_region: boolean; plausible_for_material: boolean; unintended_changes: boolean; rationale: string; provenance: Provenance } | null
  status: 'candidate' | 'approved' | 'rejected'; review_reason?: string | null; reviewed_by?: string | null
}

export interface GenerationBatch {
  id: string; project_id: string; strategy: Strategy; spec_ids: string[]; base_image_ids: string[]
  per_image: number; seed: number; generator: Provenance; job_id?: string | null; counts: Record<string, number>
  created_by: string; created_at: string
}

export interface DatasetSummary {
  id: string; name: string; purpose: Approach | 'real_test'; manifest_sha256: string; approval_policy: string
  leakage_checks: QualityCheck[]; synthetic: boolean; created_at: string; n_items: number; n_synthetic: number
  n_real_defects: number
}

export interface InspectionModel {
  id: string; name: string; approach: Approach; method: string; dataset_version_id: string
  config: Record<string, unknown>; config_sha256: string; seed: number
  status: 'queued' | 'training' | 'ready' | 'failed'; job_id?: string | null; threshold?: number | null
  threshold_rule: string; training_metrics: Record<string, unknown>; experimental: boolean; error?: string | null
  created_at: string
}

export type CI = [number, number] | null

export interface ModelMetrics {
  n_defect: number; n_normal: number; tp: number; fn: number; fp: number; tn: number
  recall: number | null; recall_ci95: CI; precision: number | null; precision_ci95: CI
  false_reject_rate: number | null; false_reject_ci95: CI; false_negatives: number
  image_auroc: number | null; image_auroc_ci95: CI; pixel_auroc: number | null; latency_ms_per_image: number
  per_category: Record<string, { n: number; detected: number; recall: number | null; recall_ci95: CI; false_negatives: number }>
  per_failure_mode: Record<string, { n: number; detected: number; recall: number; recall_ci95: CI; false_negatives: number }>
}

export interface EvaluationRun {
  id: string; model_ids: string[]; test_dataset_version_id: string; status: 'running' | 'completed' | 'failed'
  job_id?: string | null; notes: string[]; created_at: string
  results: Record<string, { model: string; approach: Approach; seed: number; threshold: number; metrics: ModelMetrics }>
}

export interface InspectionFeedback {
  id: string; fmea_record_id: string; fmea_key: string; evaluation_run_id: string; model_id: string
  n_real_defects: number; detected: number; recall: number | null; recall_ci?: [number, number] | null
  false_negatives: number; adequate: boolean | null; limitations: string[]
  review_status: 'open' | 'accepted' | 'dismissed'; reviewed_by?: string | null; failure_mode?: string | null
  model_name?: string | null; approach?: Approach | null; created_at: string
  interpretation?: string | null; interpretation_provenance?: Provenance | null
}

export interface InspectionResult {
  id: string; model_id: string; image_id: string; score: number; threshold: number
  outcome: 'pass_candidate' | 'manual_inspection' | 'potential_defect'
  boxes: { x: number; y: number; w: number; h: number; area: number }[]; latency_ms: number
  human_decision?: 'confirmed_defect' | 'no_defect' | 'uncertain' | null; human_note?: string | null
  decided_by?: string | null; draft_ncr?: Record<string, unknown> | null; created_at: string
}

export interface BenchmarkStat { mean: number; sd: number; values: number[] }
export interface BenchmarkReport {
  generated_at: string; benchmark: string; test_set: { real_defects: number; normals: number }
  train: { normal_train: number; normal_val: number }; seeds: number[]; approval_policy: string
  generator: Provenance; threshold_rule: string; notes: string[]
  summary: Record<string, {
    n_models: number; image_auroc: BenchmarkStat | null; pixel_auroc: BenchmarkStat | null; recall: BenchmarkStat | null
    precision: BenchmarkStat | null; false_reject_rate: BenchmarkStat | null; false_negatives: BenchmarkStat | null
    latency_ms: BenchmarkStat | null; per_category_recall: Record<string, BenchmarkStat | null>
    per_failure_mode_recall: Record<string, BenchmarkStat | null>
  }>
}

/** Label for benchmark summary keys such as 'fmea_guided:fused'. */
export function variantLabel(key: string): string {
  const [approach, variant] = key.split(':') as [Approach, string | undefined]
  const base = APPROACH_LABEL[approach] ?? approach
  return variant ? `${base} (${variant === 'fused' ? 'adapted PatchCore' : 'head only'})` : base
}

const json = (b: unknown) => JSON.stringify(b)
const p = (pid: string) => `/projects/${pid}`

export const APPROACH_LABEL: Record<Approach, string> = {
  normal_only: 'A · Normal-only',
  random: 'B · Random synthetic',
  fmea_types_random_location: 'B2 · FMEA types, random location',
  fmea_guided: 'C · FMEA-guided synthetic',
}

export const visionApi = {
  views: (pid: string) => apiRequest<ImageView[]>(`${p(pid)}/views`),
  createView: (pid: string, name: string) => apiRequest<ImageView>(`${p(pid)}/views`, { method: 'POST', body: json({ name }) }),
  images: (pid: string) => apiRequest<ImageAsset[]>(`${p(pid)}/images`),
  uploadImage: (pid: string, view: string, file: File, role: string, opts: { label?: string; holdout?: boolean; mask?: File } = {}) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('view_id', view)
    fd.append('role', role)
    fd.append('holdout', String(!!opts.holdout))
    if (opts.label) fd.append('defect_label', opts.label)
    if (opts.mask) fd.append('gt_mask', opts.mask)
    return apiRequest<ImageAsset>(`${p(pid)}/images`, { method: 'POST', body: fd })
  },
  imageUrl: (pid: string, id: string, kind: 'image' | 'gt' = 'image') => `${BASE}/api${p(pid)}/images/${id}/file?kind=${kind}`,
  assignSplits: (pid: string) => apiRequest<{ train: number; val: number }>(`${p(pid)}/images/assign-splits`, { method: 'POST' }),
  regions: (pid: string) => apiRequest<ImageRegion[]>(`${p(pid)}/regions`),
  createRegion: (pid: string, body: { view_id: string; name: string; polygon: [number, number][]; fmea_record_ids: string[] }) =>
    apiRequest<ImageRegion>(`${p(pid)}/regions`, { method: 'POST', body: json(body) }),
  approveRegion: (pid: string, id: string) => apiRequest<ImageRegion>(`${p(pid)}/regions/${id}/approve`, { method: 'POST' }),
  specs: (pid: string) => apiRequest<DefectSpec[]>(`${p(pid)}/specs`),
  createSpec: (pid: string, assessment_id: string, region_id: string | null, material?: string) =>
    apiRequest<DefectSpec>(`${p(pid)}/specs`, { method: 'POST', body: json({ assessment_id, region_id, material: material || null }) }),
  editSpec: (pid: string, id: string, body: Partial<Pick<DefectSpec, 'description' | 'appearance' | 'material' | 'region_id' | 'variation'>>) =>
    apiRequest<DefectSpec>(`${p(pid)}/specs/${id}`, { method: 'PATCH', body: json(body) }),
  approveSpec: (pid: string, id: string) => apiRequest<DefectSpec>(`${p(pid)}/specs/${id}/approve`, { method: 'POST' }),
  batches: (pid: string) => apiRequest<GenerationBatch[]>(`${p(pid)}/generation-batches`),
  createBatch: (pid: string, body: { strategy: Strategy; spec_ids: string[]; per_image: number; seed: number; generator: string }) =>
    apiRequest<GenerationBatch>(`${p(pid)}/generation-batches`, { method: 'POST', body: json(body) }),
  samples: (pid: string, batch: string) => apiRequest<SyntheticImage[]>(`${p(pid)}/generation-batches/${batch}/samples`),
  sampleUrl: (pid: string, id: string, kind: 'image' | 'source' | 'actual' | 'intended') => `${BASE}/api${p(pid)}/synthetic/${id}/file?kind=${kind}`,
  reviewSample: (pid: string, id: string, decision: 'approve' | 'reject', reason?: string) =>
    apiRequest<SyntheticImage>(`${p(pid)}/synthetic/${id}/review`, { method: 'POST', body: json({ decision, reason }) }),
  applyPolicy: (pid: string, batch: string, policy = 'structural_pass') =>
    apiRequest<{ approved: number; rejected: number }>(`${p(pid)}/generation-batches/${batch}/apply-policy?policy=${policy}`, { method: 'POST' }),
  datasets: (pid: string) => apiRequest<DatasetSummary[]>(`${p(pid)}/datasets`),
  createDataset: (pid: string, approach: Approach, batch_ids: string[], name: string) =>
    apiRequest<DatasetSummary>(`${p(pid)}/datasets`, { method: 'POST', body: json({ approach, batch_ids, name }) }),
  models: (pid: string) => apiRequest<InspectionModel[]>(`${p(pid)}/models`),
  createModel: (pid: string, dataset_version_id: string, name: string, seed: number, config: Record<string, unknown> = {}) =>
    apiRequest<InspectionModel>(`${p(pid)}/models`, { method: 'POST', body: json({ dataset_version_id, name, seed, config }) }),
  evaluations: (pid: string) => apiRequest<EvaluationRun[]>(`${p(pid)}/evaluations`),
  createEvaluation: (pid: string, model_ids: string[], recall_target = 0.9) =>
    apiRequest<EvaluationRun>(`${p(pid)}/evaluations`, { method: 'POST', body: json({ model_ids, recall_target }) }),
  feedback: (pid: string) => apiRequest<InspectionFeedback[]>(`${p(pid)}/inspection-feedback`),
  reviewFeedback: (pid: string, id: string, status: 'accepted' | 'dismissed', note?: string) =>
    apiRequest<InspectionFeedback>(`${p(pid)}/inspection-feedback/${id}/review`, { method: 'POST', body: json({ status, note }) }),
  feedbackAction: (pid: string, id: string) =>
    apiRequest<CorrectiveAction>(`${p(pid)}/inspection-feedback/${id}/corrective-action`, { method: 'POST' }),
  inspect: (pid: string, model_id: string, view_id: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('model_id', model_id)
    fd.append('view_id', view_id)
    return apiRequest<InspectionResult>(`${p(pid)}/inspections`, { method: 'POST', body: fd })
  },
  inspections: (pid: string) => apiRequest<InspectionResult[]>(`${p(pid)}/inspections`),
  heatmapUrl: (pid: string, id: string) => `${BASE}/api${p(pid)}/inspections/${id}/heatmap`,
  decide: (pid: string, id: string, decision: 'confirmed_defect' | 'no_defect' | 'uncertain', note?: string) =>
    apiRequest<InspectionResult>(`${p(pid)}/inspections/${id}/decision`, { method: 'POST', body: json({ decision, note }) }),
  benchmarkLatest: () => apiRequest<BenchmarkReport | null>('/evaluation/vision/latest'),
}
