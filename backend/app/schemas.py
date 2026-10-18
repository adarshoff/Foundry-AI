"""Core domain schemas (Pydantic v2).

These models are the single source of truth for persistence, API contracts and
validation of AI output. Every engineering value is optional: information that
is not present in a source document stays ``None`` and is never inferred.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------


class Provenance(BaseModel):
    """Who/what produced a piece of derived information."""

    provider: Literal["gemini", "imagen", "local_rules", "deterministic", "keyword", "engineer"]
    model: str | None = None
    fallback_reason: str | None = None  # set when Gemini was requested but failed


class SourceRef(BaseModel):
    """Location of a record inside an uploaded document."""

    document_id: str
    document_name: str
    page: int | None = None  # 1-based PDF page
    table_index: int | None = None  # 1-based table index on the page
    sheet: str | None = None  # Excel sheet name
    row: int | None = None  # Excel row number, or 1-based data row in a PDF table
    text: str = ""  # verbatim row/excerpt text used as evidence

    def label(self) -> str:
        if self.sheet is not None:
            return f"{self.document_name} › {self.sheet} › row {self.row}"
        parts = [self.document_name]
        if self.page is not None:
            parts.append(f"p.{self.page}")
        if self.row is not None:
            parts.append(f"row {self.row}")
        return " › ".join(parts)


# ---------------------------------------------------------------------------
# Projects & documents
# ---------------------------------------------------------------------------


class DocumentKind(str, Enum):
    fmea = "fmea"
    control_plan = "control_plan"


ProjectKind = Literal["user", "sample", "benchmark"]


class Project(BaseModel):
    id: str = Field(default_factory=lambda: new_id("prj"))
    name: str
    description: str = ""
    # user = engineer-created project; sample = bundled demonstration; benchmark = public dataset used for
    # controlled evaluation. Generic code never branches on kind except to label output.
    kind: ProjectKind = "user"
    source_id: str | None = None  # sample / benchmark registry id
    is_demo: bool = False  # kept for API compatibility: True for sample and benchmark projects
    created_at: datetime = Field(default_factory=utcnow)


class ColumnMapping(BaseModel):
    """Proposed or confirmed interpretation of one source column."""

    table: str  # stable table key, e.g. "sheet:PFMEA" or "page:1:table:1"
    column: int  # 0-based column index in the table
    header: str = ""
    field: str | None = None  # schema field, or None when the column is not extracted
    method: Literal["rules", "template_memory", "gemini", "engineer", "none"] = "none"
    confidence: float = 0.0
    status: Literal["accepted", "needs_review", "confirmed", "ignored"] = "needs_review"
    reason: str = ""
    samples: list[str] = Field(default_factory=list)  # first non-empty cell values (evidence for the reviewer)


class ExtractionSummary(BaseModel):
    record_count: int = 0
    method: str = ""  # table_rules | table_gemini_mapping | table_engineer_mapping | gemini_text | none
    provenance: Provenance | None = None
    column_mapping: dict[str, str | None] = Field(default_factory=dict)  # header -> field
    warnings: list[str] = Field(default_factory=list)
    duration_ms: int = 0
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)


class MappingMemory(BaseModel):
    """Header interpretations confirmed by an engineer, re-applied to later uploads in the same project."""

    id: str = Field(default_factory=lambda: new_id("mem"))
    project_id: str
    kind: str  # DocumentKind value
    header_norm: str
    field: str | None  # None = engineer chose to ignore this column
    confirmed_by: str
    confirmed_at: datetime = Field(default_factory=utcnow)


class Document(BaseModel):
    id: str = Field(default_factory=lambda: new_id("doc"))
    project_id: str
    kind: DocumentKind
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    storage_uri: str
    revision: int = 1
    revision_of: str | None = None  # document id of the previous revision
    # mapping_review = records were extracted from confident columns, but an engineer must review the
    # proposed column interpretation before the extraction is considered complete.
    status: Literal["uploaded", "processing", "extracted", "mapping_review", "failed"] = "uploaded"
    error: str | None = None
    extraction: ExtractionSummary | None = None
    schema_mapping: list[ColumnMapping] = Field(default_factory=list)
    mapping_confirmed_by: str | None = None
    job_id: str | None = None
    uploaded_at: datetime = Field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# Extracted engineering records
# ---------------------------------------------------------------------------


class FMEARecord(BaseModel):
    id: str = Field(default_factory=lambda: new_id("fm"))
    project_id: str
    document_id: str
    record_id: str | None = None  # identifier as written in the document
    product_id: str | None = None
    process_step: str | None = None
    component_id: str | None = None
    failure_mode: str | None = None
    failure_effect: str | None = None
    potential_cause: str | None = None
    severity: int | None = None
    occurrence: int | None = None
    detection: int | None = None
    prevention_controls: str | None = None
    detection_controls: str | None = None
    recommended_actions: str | None = None
    defect_type: str | None = None  # only when the document states it
    defect_location: str | None = None  # only when the document states it
    raw_values: dict[str, str] = Field(default_factory=dict)  # unparseable originals
    source: SourceRef
    extraction_method: str = "table_rules"
    corrected_fields: list[str] = Field(default_factory=list)

    @property
    def key(self) -> str:
        """Stable cross-revision key used to compare findings."""
        return self.record_id or self.id


class ControlPlanRecord(BaseModel):
    id: str = Field(default_factory=lambda: new_id("cp"))
    project_id: str
    document_id: str
    record_id: str | None = None
    process_step: str | None = None
    component_id: str | None = None
    characteristic: str | None = None
    control_method: str | None = None
    inspection_type: str | None = None
    acceptance_criteria: str | None = None
    frequency: str | None = None
    responsible_role: str | None = None
    reaction_plan: str | None = None
    linked_equipment: str | None = None
    raw_values: dict[str, str] = Field(default_factory=dict)
    source: SourceRef
    extraction_method: str = "table_rules"
    corrected_fields: list[str] = Field(default_factory=list)

    @property
    def key(self) -> str:
        return self.record_id or self.id


FMEA_FIELDS = [
    "record_id", "product_id", "process_step", "component_id", "failure_mode", "failure_effect",
    "potential_cause", "severity", "occurrence", "detection", "prevention_controls",
    "detection_controls", "recommended_actions", "defect_type", "defect_location",
]
CONTROL_PLAN_FIELDS = [
    "record_id", "process_step", "component_id", "characteristic", "control_method", "inspection_type",
    "acceptance_criteria", "frequency", "responsible_role", "reaction_plan", "linked_equipment",
]
SCORE_FIELDS = ("severity", "occurrence", "detection")


# ---------------------------------------------------------------------------
# Asynchronous jobs
# ---------------------------------------------------------------------------


class Job(BaseModel):
    id: str = Field(default_factory=lambda: new_id("job"))
    project_id: str
    type: str  # document.extract | document.reextract | vision.generate | vision.train | vision.evaluate ...
    status: Literal["queued", "running", "succeeded", "failed"] = "queued"
    progress: float = 0.0  # 0..1
    stage: str = ""
    subject_id: str | None = None  # main entity the job works on (document, dataset, model ...)
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_by: str = "system"
    created_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None


# ---------------------------------------------------------------------------
# Visual inspectability (bridge between Engine A and Engine B)
# ---------------------------------------------------------------------------

# Generic, product-independent visual defect taxonomy used for defect specifications and generation.
DEFECT_CATEGORIES = [
    "crack", "scratch", "discoloration", "deformation", "contamination", "missing_material",
    "excess_material", "marking", "misassembly", "other",
]


class VisualAssessment(BaseModel):
    """Is this failure mode plausibly detectable by camera-based inspection of the product surface?"""

    id: str = Field(default_factory=lambda: new_id("vis"))
    project_id: str
    document_id: str
    fmea_record_id: str
    fmea_key: str
    camera_inspectable: Literal["yes", "no", "uncertain"]
    defect_category: str | None = None  # one of DEFECT_CATEGORIES
    location_text: str | None = None  # verbatim span from the FMEA record describing where
    basis: str = ""
    evidence_quote: str = ""  # verbatim span from the record supporting the assessment
    evidence_verified: bool = False
    provenance: Provenance
    status: Literal["proposed", "approved", "rejected"] = "proposed"
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


class CoverageClass(str, Enum):
    documented = "documented_coverage"
    inadequate = "potentially_inadequate"
    no_match = "no_matching_control"
    review = "requires_review"


class AuditMode(str, Enum):
    hybrid = "hybrid"  # deterministic candidates + semantic judge + deterministic checks
    keyword_baseline = "keyword_baseline"  # lexical match + deterministic checks
    llm_only = "llm_only"  # Gemini classifies directly, no deterministic checks


class AuditConfig(BaseModel):
    """Configurable engineering requirements. Organisations rank risk differently."""

    risk_method: Literal["rpn", "severity", "severity_occurrence"] = "rpn"
    score_min: int = 1
    score_max: int = 10
    rpn_high_threshold: int = 100
    severity_high_threshold: int = 9
    # A related control does not settle a failure mode whose own FMEA rates it high severity AND practically
    # undetectable: it stays for engineering review (AIAG logic: high S with high D needs action).
    weak_detection_severity: int = 8
    weak_detection_rating: int = 8
    so_high_threshold: int = 40
    required_control_fields: list[str] = Field(
        default_factory=lambda: ["control_method", "acceptance_criteria", "frequency", "reaction_plan"]
    )
    vague_acceptance_phrases: list[str] = Field(
        default_factory=lambda: [
            "ok", "good", "acceptable", "as required", "as needed", "per spec", "per specification",
            "to spec", "visual ok", "no issue", "tbd", "n/a", "na", "-", "see drawing", "within limits",
        ]
    )
    vague_reaction_phrases: list[str] = Field(
        default_factory=lambda: [
            "as required", "as needed", "appropriate action", "take action", "inform", "notify",
            "tbd", "n/a", "na", "-", "if necessary", "handle accordingly", "follow procedure", "escalate",
        ]
    )
    candidate_top_k: int = 5


class IssueCode(str, Enum):
    fmea_missing_field = "FMEA_MISSING_FIELD"
    fmea_invalid_score = "FMEA_INVALID_SCORE"
    fmea_no_documented_controls = "FMEA_NO_DOCUMENTED_CONTROLS"
    no_matching_control = "NO_MATCHING_CONTROL"
    missing_control_field = "CONTROL_MISSING_FIELD"
    vague_acceptance = "CONTROL_VAGUE_ACCEPTANCE_CRITERIA"
    vague_reaction = "CONTROL_VAGUE_REACTION_PLAN"
    process_step_mismatch = "PROCESS_STEP_MISMATCH"
    component_mismatch = "COMPONENT_MISMATCH"
    partial_semantic_match = "PARTIAL_SEMANTIC_MATCH"
    unverified_citation = "UNVERIFIED_CITATION"
    judge_unavailable = "SEMANTIC_JUDGE_UNAVAILABLE"
    weak_detection = "FMEA_HIGH_SEVERITY_WEAK_DETECTION"


class Issue(BaseModel):
    code: IssueCode
    level: Literal["blocking", "warning", "info"]
    message: str
    field: str | None = None
    record_id: str | None = None  # internal id of the record the issue is about


class ControlLink(BaseModel):
    control_id: str  # internal ControlPlanRecord.id
    relation: Literal["addresses", "partially_addresses", "unrelated"]
    control_type: Literal["prevention", "detection", "unknown"] = "unknown"
    rationale: str = ""
    candidate_score: float = 0.0
    fmea_quote: str = ""
    control_quote: str = ""
    evidence_verified: bool = False
    judged_by: Provenance


class RiskProfile(BaseModel):
    severity: int | None = None
    occurrence: int | None = None
    detection: int | None = None
    rpn: int | None = None
    high_priority: bool = False
    basis: str = ""


class Finding(BaseModel):
    id: str = Field(default_factory=lambda: new_id("fnd"))
    project_id: str
    run_id: str
    fmea_record_id: str
    fmea_key: str
    component_id: str | None = None
    classification: CoverageClass
    priority_score: float = 0.0
    risk: RiskProfile
    links: list[ControlLink] = Field(default_factory=list)
    primary_control_id: str | None = None
    issues: list[Issue] = Field(default_factory=list)
    explanation: str = ""
    explanation_provenance: Provenance | None = None
    next_action: str = ""
    uncertainty: list[str] = Field(default_factory=list)
    review_status: Literal["unreviewed", "confirmed", "dismissed", "needs_info"] = "unreviewed"
    review_note: str | None = None
    reviewed_at: datetime | None = None


class AuditRun(BaseModel):
    id: str = Field(default_factory=lambda: new_id("run"))
    project_id: str
    fmea_document_id: str
    control_plan_document_id: str
    mode: AuditMode = AuditMode.hybrid
    config: AuditConfig = Field(default_factory=AuditConfig)
    provenance: Provenance
    baseline_run_id: str | None = None  # set for revalidation runs
    status: Literal["running", "completed", "failed"] = "running"
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    duration_ms: int = 0
    llm_calls: int = 0
    counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Corrective actions
# ---------------------------------------------------------------------------


class CorrectiveActionDraft(BaseModel):
    identified_issue: str
    supporting_evidence: list[str] = Field(default_factory=list)
    potential_impact: str
    proposed_improvement: str
    requires_engineering_confirmation: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)  # internal record ids


class DraftValidation(BaseModel):
    passed: bool
    unsupported_values: list[str] = Field(default_factory=list)
    invalid_references: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ReviewEvent(BaseModel):
    action: Literal["generated", "edited", "approved", "rejected", "clarification_requested", "revalidated"]
    actor: str
    comment: str | None = None
    timestamp: datetime = Field(default_factory=utcnow)


class CorrectiveAction(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ca"))
    project_id: str
    finding_id: str
    feedback_id: str | None = None  # set when drafted from measured inspection performance
    run_id: str
    fmea_key: str
    status: Literal["draft", "approved", "rejected", "clarification_requested"] = "draft"
    ai_draft: CorrectiveActionDraft
    current: CorrectiveActionDraft
    provenance: Provenance
    validation: DraftValidation
    history: list[ReviewEvent] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# Components / 3D mapping
# ---------------------------------------------------------------------------


class ComponentMapping(BaseModel):
    id: str = Field(default_factory=lambda: new_id("map"))
    project_id: str
    component_id: str  # identifier used in the FMEA / control plan
    mesh_name: str  # node name inside the GLB asset
    label: str = ""
    status: Literal["proposed", "approved"] = "proposed"
    approved_by: str | None = None
    approved_at: datetime | None = None


class ModelAsset(BaseModel):
    id: str = Field(default_factory=lambda: new_id("mdl"))
    project_id: str
    filename: str
    storage_uri: str
    size_bytes: int
    sha256: str
    uploaded_at: datetime = Field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


class AuditEvent(BaseModel):
    id: str = Field(default_factory=lambda: new_id("evt"))
    project_id: str
    type: str
    message: str
    actor: str = "system"
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# Engine B — visual inspection intelligence
#
# Every artefact carries the FMEARecord id it was derived from (``fmea_record_id``) so the chain
# FMEA → defect spec → synthetic sample → dataset → model → evaluation → feedback is substantiated by stored ids.
# ---------------------------------------------------------------------------


class ImageView(BaseModel):
    """A camera setup (fixture, pose, optics). Image regions are defined per view in normalised coordinates."""

    id: str = Field(default_factory=lambda: new_id("view"))
    project_id: str
    name: str
    description: str = ""
    created_at: datetime = Field(default_factory=utcnow)


ImageRole = Literal["normal", "real_defect", "inspection"]


class ImageAsset(BaseModel):
    """An uploaded / imported product image. Real defect images are evaluation data only."""

    id: str = Field(default_factory=lambda: new_id("img"))
    project_id: str
    view_id: str
    filename: str
    storage_uri: str
    sha256: str
    width: int
    height: int
    role: ImageRole
    # train / val / test: assigned once, never changed. Test images can never be generation sources or training data.
    split: Literal["train", "val", "test"] | None = None
    group_id: str | None = None  # acquisition group (part, session); splits never separate a group
    defect_label: str | None = None  # dataset-specific label of a real defect image (e.g. "crack")
    gt_mask_uri: str | None = None  # ground-truth defect mask supplied with the image, if any
    origin: Literal["upload", "benchmark"] = "upload"
    read_only: bool = False
    uploaded_at: datetime = Field(default_factory=utcnow)


class ImageRegion(BaseModel):
    """Engineer-approved 2-D region of a view where a failure mode / component can occur.

    Independent of the 3D component mapping: CAD coordinates are never assumed to correspond to image pixels.
    """

    id: str = Field(default_factory=lambda: new_id("reg"))
    project_id: str
    view_id: str
    name: str
    polygon: list[tuple[float, float]]  # normalised (x, y) in [0, 1]
    restrict_to_foreground: bool = True  # intersect with the part's foreground at generation time
    fmea_record_ids: list[str] = Field(default_factory=list)
    component_id: str | None = None
    status: Literal["proposed", "approved"] = "proposed"
    approved_by: str | None = None
    approved_at: datetime | None = None
    note: str = ""


class DefectVariation(BaseModel):
    """Bounds within which generated defects may vary (relative to the shorter image side)."""

    size_min: float = 0.04
    size_max: float = 0.18
    width_min: float = 0.002
    width_max: float = 0.008
    intensity_min: float = 0.25
    intensity_max: float = 0.7
    count_min: int = 1
    count_max: int = 1


class DefectSpec(BaseModel):
    """Structured synthetic-defect specification derived from one visually inspectable FMEA failure mode."""

    id: str = Field(default_factory=lambda: new_id("spec"))
    project_id: str
    fmea_record_id: str
    fmea_key: str
    assessment_id: str | None = None
    defect_category: str  # DEFECT_CATEGORIES
    component_id: str | None = None
    description: str
    material: str | None = None  # only when stated by the engineer / documents
    region_id: str | None = None  # approved ImageRegion
    appearance: str = ""
    variation: DefectVariation = Field(default_factory=DefectVariation)
    constraints: list[str] = Field(default_factory=list)
    source_quote: str = ""  # verbatim FMEA text the spec is based on
    provenance: Provenance
    status: Literal["draft", "approved", "rejected"] = "draft"
    approved_by: str | None = None
    approved_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)


class QualityCheck(BaseModel):
    name: str
    passed: bool
    value: float | None = None
    threshold: float | None = None
    detail: str = ""


class GeminiSampleReview(BaseModel):
    matches_category: bool
    in_intended_region: bool
    plausible_for_material: bool
    unintended_changes: bool
    rationale: str
    provenance: Provenance


class SyntheticImage(BaseModel):
    id: str = Field(default_factory=lambda: new_id("syn"))
    project_id: str
    batch_id: str
    strategy: Literal["fmea_guided", "random", "fmea_types_random_location"]
    spec_id: str | None = None  # None for the random baseline (no FMEA knowledge)
    fmea_record_id: str | None = None
    defect_category: str
    base_image_id: str
    storage_uri: str
    intended_mask_uri: str  # requested generation region (NOT ground truth)
    actual_mask_uri: str | None = None  # pixels that actually changed (image differencing)
    reviewed_mask_uri: str | None = None  # engineer-reviewed annotation, if any
    generator: Provenance
    params: dict[str, Any] = Field(default_factory=dict)
    seed: int
    checks: list[QualityCheck] = Field(default_factory=list)
    structural_passed: bool | None = None
    gemini_review: GeminiSampleReview | None = None
    status: Literal["candidate", "approved", "rejected"] = "candidate"
    review_reason: str | None = None
    reviewed_by: str | None = None  # engineer, or "policy:<name>" for documented auto-approval policies
    created_at: datetime = Field(default_factory=utcnow)


class GenerationBatch(BaseModel):
    id: str = Field(default_factory=lambda: new_id("gen"))
    project_id: str
    strategy: Literal["fmea_guided", "random", "fmea_types_random_location"]
    spec_ids: list[str] = Field(default_factory=list)
    base_image_ids: list[str] = Field(default_factory=list)
    per_image: int = 1
    seed: int = 0
    generator: Provenance
    job_id: str | None = None
    counts: dict[str, int] = Field(default_factory=dict)
    created_by: str = "engineer"
    created_at: datetime = Field(default_factory=utcnow)


class DatasetItem(BaseModel):
    image_id: str  # ImageAsset or SyntheticImage id
    kind: Literal["real", "synthetic"]
    label: Literal[0, 1]
    split: Literal["train", "val", "test"]
    mask_uri: str | None = None
    fmea_record_id: str | None = None
    defect_label: str | None = None


class DatasetVersion(BaseModel):
    """Immutable, hashed manifest of the images used to train or evaluate a model."""

    id: str = Field(default_factory=lambda: new_id("ds"))
    project_id: str
    name: str
    purpose: Literal["normal_only", "random", "fmea_guided", "fmea_types_random_location", "real_test"]
    items: list[DatasetItem]
    manifest_sha256: str
    approval_policy: str  # how synthetic samples were admitted, e.g. "engineer" or "policy:structural_pass"
    leakage_checks: list[QualityCheck] = Field(default_factory=list)
    synthetic: bool = False
    created_by: str = "engineer"
    created_at: datetime = Field(default_factory=utcnow)


class InspectionModel(BaseModel):
    id: str = Field(default_factory=lambda: new_id("mdl"))
    project_id: str
    name: str
    approach: Literal["normal_only", "random", "fmea_guided", "fmea_types_random_location"]
    method: str  # e.g. patchcore_resnet18 | patch_classifier_resnet18
    dataset_version_id: str
    config: dict[str, Any] = Field(default_factory=dict)
    config_sha256: str = ""
    seed: int = 0
    status: Literal["queued", "training", "ready", "failed"] = "queued"
    job_id: str | None = None
    artifact_uri: str | None = None
    threshold: float | None = None
    threshold_rule: str = ""
    training_metrics: dict[str, Any] = Field(default_factory=dict)
    experimental: bool = True  # never qualified for production use
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class DefectLabelMapping(BaseModel):
    """Explicit, approved link between a dataset defect label and the FMEA failure mode it represents."""

    id: str = Field(default_factory=lambda: new_id("dlm"))
    project_id: str
    defect_label: str
    fmea_record_id: str
    approved_by: str
    approved_at: datetime = Field(default_factory=utcnow)


class EvaluationRun(BaseModel):
    id: str = Field(default_factory=lambda: new_id("eval"))
    project_id: str
    model_ids: list[str]
    test_dataset_version_id: str
    status: Literal["running", "completed", "failed"] = "running"
    job_id: str | None = None
    results: dict[str, Any] = Field(default_factory=dict)  # per model id: metrics, per-category, per-FM, CIs
    notes: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


class InspectionResult(BaseModel):
    """One inference on an uploaded image, with the engineer's decision. Never a final disposition."""

    id: str = Field(default_factory=lambda: new_id("insp"))
    project_id: str
    model_id: str
    image_id: str
    score: float
    threshold: float
    outcome: Literal["pass_candidate", "manual_inspection", "potential_defect"]
    heatmap_uri: str | None = None
    boxes: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: float = 0.0
    human_decision: Literal["confirmed_defect", "no_defect", "uncertain"] | None = None
    human_note: str | None = None
    decided_by: str | None = None
    draft_ncr: dict[str, Any] | None = None  # draft non-conformance record (not issued)
    created_at: datetime = Field(default_factory=utcnow)


class InspectionFeedback(BaseModel):
    """Measured inspection performance linked back to an FMEA failure mode for quality-engineering review."""

    id: str = Field(default_factory=lambda: new_id("fb"))
    project_id: str
    fmea_record_id: str
    fmea_key: str
    evaluation_run_id: str
    model_id: str
    test_dataset_version_id: str
    n_real_defects: int
    detected: int
    recall: float | None
    recall_ci: tuple[float, float] | None = None
    false_negatives: int
    adequate: bool | None  # None = too few examples to judge
    limitations: list[str] = Field(default_factory=list)
    review_status: Literal["open", "accepted", "dismissed"] = "open"
    reviewed_by: str | None = None
    review_note: str | None = None
    interpretation: str | None = None  # plain-language reading of the measured numbers (ADK Workflow 5)
    interpretation_provenance: Provenance | None = None
    created_at: datetime = Field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# ADK multi-agent layer: persisted execution records
# ---------------------------------------------------------------------------


class AgentToolCall(BaseModel):
    """One tool invocation by an ADK agent, with the deterministic validation outcome."""

    agent: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    accepted: bool = True
    reason: str = ""
    source_refs: list[str] = Field(default_factory=list)  # stored record ids the call referred to
    at: datetime = Field(default_factory=utcnow)


class AgentStep(BaseModel):
    node: str
    kind: Literal["function", "agent", "gate"]
    status: Literal["started", "completed", "skipped", "failed"] = "completed"
    detail: str = ""
    at: datetime = Field(default_factory=utcnow)


class AgentRun(BaseModel):
    id: str = Field(default_factory=lambda: new_id("agt"))
    project_id: str
    workflow: str
    status: Literal["running", "completed", "awaiting_review", "failed"] = "running"
    inputs: dict[str, Any] = Field(default_factory=dict)
    provider: Provenance
    adk_version: str = ""
    steps: list[AgentStep] = Field(default_factory=list)
    # Stored in AgentToolCallChunk documents (a run on a large FMEA makes thousands of calls; one Firestore
    # document holds at most 1 MiB). Lists omit them; the run detail endpoint reassembles them.
    tool_calls: list[AgentToolCall] = Field(default_factory=list)
    tool_call_count: int = 0
    rejected_tool_calls: int = 0
    tool_call_chunks: int = 0
    progress: str = ""  # live status of the running workflow, e.g. "relation_judge: 340/1000 failure modes"
    outputs: dict[str, Any] = Field(default_factory=dict)
    llm_calls: int = 0
    loop_rounds: int = 0
    error: str | None = None
    created_by: str = "engineer"
    created_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None


class AgentToolCallChunk(BaseModel):
    """A block of an agent run's tool calls (kept out of the AgentRun document so it stays small)."""
    id: str  # <run id>_<index>
    project_id: str
    run_id: str
    index: int
    calls: list[AgentToolCall] = Field(default_factory=list)


class UsageCounter(BaseModel):
    """Daily spend counters for the public-demo guard (one document per UTC day)."""
    id: str  # usage_YYYY-MM-DD
    counts: dict[str, int] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=utcnow)
