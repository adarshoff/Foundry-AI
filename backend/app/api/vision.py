"""Visual inspection intelligence endpoints (Engine B)."""

from __future__ import annotations

import random
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from ..config import get_settings
from ..db import Database
from ..jobs import get_runner
from ..llm import GeminiClient
from ..public import check_paid_images, public_mode
from ..schemas import (
    DEFECT_CATEGORIES, CorrectiveAction, DatasetVersion, DefectSpec, DefectVariation, EvaluationRun, FMEARecord,
    GenerationBatch, ImageAsset, ImageRegion, ImageView, InspectionFeedback, InspectionModel, InspectionResult, Job,
    Provenance, SyntheticImage, VisualAssessment, utcnow,
)
from ..security import sanitize_filename
from ..storage import Storage
from ..services.vision import workflow as vw
from ..services.workflow import record_event, require_project
from .deps import actor_dep, db_dep, llm_dep, storage_dep

vw_require = vw._require

router = APIRouter(tags=["vision"])


@router.get("/projects/{project_id}/visual-assessments")
def list_assessments(project_id: str, document_id: str | None = None, db: Database = Depends(db_dep)) -> list[dict]:
    """Camera-inspectability proposals per failure mode, with the failure-mode record they refer to."""
    require_project(db, project_id)
    items = db.list(VisualAssessment, project_id=project_id, parent_id=document_id)
    out = []
    for a in items:
        fm = db.get(FMEARecord, a.fmea_record_id)
        out.append(a.model_dump(mode="json") | {"failure_mode": fm.failure_mode if fm else None,
                                                "component_id": fm.component_id if fm else None,
                                                "process_step": fm.process_step if fm else None})
    return out


class AssessmentReview(BaseModel):
    decision: Literal["approve", "reject"]
    camera_inspectable: Literal["yes", "no", "uncertain"] | None = None
    defect_category: str | None = None
    location_text: str | None = None
    note: str | None = None


@router.post("/projects/{project_id}/visual-assessments/{assessment_id}/review", response_model=VisualAssessment)
def review_assessment(project_id: str, assessment_id: str, body: AssessmentReview, db: Database = Depends(db_dep),
                      actor: str = Depends(actor_dep)):
    """Engineer approves (optionally corrected) or rejects a visual-inspectability proposal."""
    a = db.get(VisualAssessment, assessment_id)
    if a is None or a.project_id != project_id:
        raise HTTPException(404, "Assessment not found")
    if body.defect_category is not None and body.defect_category not in DEFECT_CATEGORIES:
        raise HTTPException(400, f"defect_category must be one of {DEFECT_CATEGORIES}")
    if body.camera_inspectable:
        a.camera_inspectable = body.camera_inspectable
    if body.defect_category is not None:
        a.defect_category = body.defect_category
    if body.location_text is not None:
        a.location_text = body.location_text.strip() or None
    a.status = "approved" if body.decision == "approve" else "rejected"
    a.reviewed_by, a.reviewed_at, a.review_note = actor, utcnow(), body.note
    db.put(a)
    record_event(db, project_id, "visual.reviewed",
                 f"{a.fmea_key}: visual inspectability {a.status} ({a.camera_inspectable}, {a.defect_category})",
                 actor=actor, assessment_id=a.id)
    return a


# ---------------------------------------------------------------------------
# Views, images, regions
# ---------------------------------------------------------------------------


class ViewCreate(BaseModel):
    name: str
    description: str = ""


@router.get("/projects/{project_id}/views", response_model=list[ImageView])
def list_views(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return db.list(ImageView, project_id=project_id)


@router.post("/projects/{project_id}/views", response_model=ImageView, status_code=201)
def create_view(project_id: str, body: ViewCreate, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    if not body.name.strip():
        raise HTTPException(400, "A view name is required")
    view = ImageView(project_id=project_id, name=body.name.strip()[:120], description=body.description[:500])
    db.put(view)
    record_event(db, project_id, "view.created", f"Camera view '{view.name}' created", actor=actor)
    return view


IMAGE_TYPES = {".png": ("png", "image/png"), ".jpg": ("jpg", "image/jpeg"), ".jpeg": ("jpg", "image/jpeg"),
               ".bmp": ("bmp", "image/bmp")}


async def _read_image(file: UploadFile) -> tuple[str, bytes]:
    limit = get_settings().max_image_upload_mb
    data = await file.read(limit * 1024 * 1024 + 1)
    name = sanitize_filename(file.filename or "image.png")
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in IMAGE_TYPES:
        raise HTTPException(415, f"Unsupported image type '{ext}'. Allowed: {', '.join(sorted(IMAGE_TYPES))}")
    if not data:
        raise HTTPException(400, "Uploaded image is empty")
    if len(data) > limit * 1024 * 1024:
        raise HTTPException(413, f"Image exceeds the {limit} MB limit")
    return name, data


@router.post("/projects/{project_id}/images", response_model=ImageAsset, status_code=201)
async def upload_image(project_id: str, file: UploadFile = File(...), view_id: str = Form(...),
                       role: Literal["normal", "real_defect", "inspection"] = Form("normal"),
                       group_id: str | None = Form(None), defect_label: str | None = Form(None),
                       holdout: bool = Form(False), gt_mask: UploadFile | None = File(None), db: Database = Depends(db_dep),
                       storage: Storage = Depends(storage_dep), actor: str = Depends(actor_dep)):
    """Upload a normal product image (training source), a labelled real defect (held-out test only) or an image
    to inspect. Real defect images are always assigned to the test split; ``holdout`` puts a normal image into the
    test split (to measure false rejects). Other normal images are split train/val by ``assign-splits``."""
    require_project(db, project_id)
    vw_require(db, ImageView, view_id, project_id, "View")
    name, data = await _read_image(file)
    mask = (await _read_image(gt_mask))[1] if gt_mask is not None and gt_mask.filename else None
    img = vw.add_image(db, storage, project_id, view_id, name, data, role, group_id=group_id or None,
                       split="test" if holdout and role == "normal" else None,
                       defect_label=(defect_label or None) if role == "real_defect" else None, gt_mask=mask)
    return img


@router.get("/projects/{project_id}/images", response_model=list[ImageAsset])
def list_images(project_id: str, role: str | None = None, split: str | None = None, view_id: str | None = None,
                db: Database = Depends(db_dep)):
    require_project(db, project_id)
    out = db.list(ImageAsset, project_id=project_id, parent_id=view_id)
    return [i for i in out if (role is None or i.role == role) and (split is None or i.split == split)]


@router.get("/projects/{project_id}/images/{image_id}/file")
def image_file(project_id: str, image_id: str, kind: Literal["image", "gt"] = "image", db: Database = Depends(db_dep),
               storage: Storage = Depends(storage_dep)):
    img = vw_require(db, ImageAsset, image_id, project_id, "Image")
    uri = img.storage_uri if kind == "image" else img.gt_mask_uri
    if not uri:
        raise HTTPException(404, "No such file")
    return Response(storage.load(uri), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/projects/{project_id}/images/assign-splits")
def assign_splits(project_id: str, val_fraction: float = 0.2, seed: int = 0, db: Database = Depends(db_dep),
                  actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    if not 0.05 <= val_fraction <= 0.5:
        raise HTTPException(400, "val_fraction must be between 0.05 and 0.5")
    result = vw.assign_splits(db, project_id, val_fraction, seed)
    record_event(db, project_id, "images.split", f"Normal images split: {result}", actor=actor)
    return result


class RegionCreate(BaseModel):
    view_id: str
    name: str
    polygon: list[tuple[float, float]]
    fmea_record_ids: list[str] = []
    component_id: str | None = None
    restrict_to_foreground: bool = True
    note: str = ""


@router.get("/projects/{project_id}/regions", response_model=list[ImageRegion])
def list_regions(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return db.list(ImageRegion, project_id=project_id)


@router.post("/projects/{project_id}/regions", response_model=ImageRegion, status_code=201)
def create_region(project_id: str, body: RegionCreate, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    """Engineer-drawn 2-D region (normalised polygon). Created as 'proposed' until approved."""
    require_project(db, project_id)
    vw_require(db, ImageView, body.view_id, project_id, "View")
    if len(body.polygon) < 3 or any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in body.polygon):
        raise HTTPException(400, "A region needs >= 3 points with normalised coordinates in [0, 1]")
    for fid in body.fmea_record_ids:
        vw_require(db, FMEARecord, fid, project_id, "FMEA record")
    region = ImageRegion(project_id=project_id, view_id=body.view_id, name=body.name.strip()[:120] or "Region",
                         polygon=body.polygon, fmea_record_ids=body.fmea_record_ids, component_id=body.component_id,
                         restrict_to_foreground=body.restrict_to_foreground, note=body.note[:500])
    db.put(region)
    record_event(db, project_id, "region.proposed", f"Image region '{region.name}' drawn", actor=actor)
    return region


@router.post("/projects/{project_id}/regions/{region_id}/approve", response_model=ImageRegion)
def approve_region(project_id: str, region_id: str, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    region = vw_require(db, ImageRegion, region_id, project_id, "Region")
    region.status, region.approved_by, region.approved_at = "approved", actor, utcnow()
    db.put(region)
    record_event(db, project_id, "region.approved", f"Image region '{region.name}' approved", actor=actor)
    return region


# ---------------------------------------------------------------------------
# Defect specifications
# ---------------------------------------------------------------------------


class SpecCreate(BaseModel):
    assessment_id: str
    region_id: str | None = None
    material: str | None = None


class SpecEdit(BaseModel):
    description: str | None = None
    appearance: str | None = None
    material: str | None = None
    region_id: str | None = None
    variation: DefectVariation | None = None
    constraints: list[str] | None = None


@router.get("/projects/{project_id}/specs", response_model=list[DefectSpec])
def list_specs(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return db.list(DefectSpec, project_id=project_id)


@router.post("/projects/{project_id}/specs", response_model=DefectSpec, status_code=201)
def create_spec(project_id: str, body: SpecCreate, db: Database = Depends(db_dep),
                llm: GeminiClient | None = Depends(llm_dep), actor: str = Depends(actor_dep)):
    """ADK Workflow 3: the defect_spec_agent proposes the spec through a validated tool; it is created as a
    DRAFT and must be approved by an engineer (human gate)."""
    from ..services.agents.vision_workflows import run_defect_specification

    vw_require(db, VisualAssessment, body.assessment_id, project_id, "Assessment")
    _, specs = run_defect_specification(db, project_id, [{"assessment_id": body.assessment_id,
                                                          "region_id": body.region_id, "material": body.material}],
                                        actor)
    return specs[0]


@router.patch("/projects/{project_id}/specs/{spec_id}", response_model=DefectSpec)
def edit_spec(project_id: str, spec_id: str, body: SpecEdit, db: Database = Depends(db_dep),
              actor: str = Depends(actor_dep)):
    spec = vw_require(db, DefectSpec, spec_id, project_id, "Spec")
    if spec.status == "approved":
        raise HTTPException(409, "Approved specs are immutable; draft a new one")
    if body.region_id is not None:
        vw_require(db, ImageRegion, body.region_id, project_id, "Region")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(spec, field, DefectVariation(**value) if field == "variation" else value)
    if spec.variation.size_min > spec.variation.size_max or spec.variation.width_min > spec.variation.width_max:
        raise HTTPException(400, "Variation minimum exceeds maximum")
    spec.provenance = Provenance(provider="engineer")
    db.put(spec)
    return spec


@router.post("/projects/{project_id}/specs/{spec_id}/approve", response_model=DefectSpec)
def approve_spec(project_id: str, spec_id: str, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    return vw.approve_spec(db, vw_require(db, DefectSpec, spec_id, project_id, "Spec"), actor)


# ---------------------------------------------------------------------------
# Generation, sample review
# ---------------------------------------------------------------------------


class BatchCreate(BaseModel):
    strategy: Literal["fmea_guided", "random", "fmea_types_random_location"] = "fmea_guided"
    spec_ids: list[str] = []
    base_image_ids: list[str] = []  # default: all normal training images
    per_image: int = 1
    seed: int = 0
    generator: Literal["auto", "local", "gemini_image", "imagen"] = "auto"
    gemini_screen: bool = True


@router.post("/projects/{project_id}/generation-batches", response_model=GenerationBatch, status_code=201)
def create_batch(project_id: str, body: BatchCreate, db: Database = Depends(db_dep),
                 storage: Storage = Depends(storage_dep), llm: GeminiClient | None = Depends(llm_dep),
                 actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    if not 1 <= body.per_image <= 10:
        raise HTTPException(400, "per_image must be between 1 and 10")
    for sid in body.spec_ids:
        spec = vw_require(db, DefectSpec, sid, project_id, "Spec")
        if spec.status != "approved":
            raise HTTPException(409, f"Spec {spec.fmea_key} is not approved")
    if body.strategy != "random" and not body.spec_ids:
        raise HTTPException(400, "Select at least one approved defect specification")
    bases = body.base_image_ids or [i.id for i in db.list(ImageAsset, project_id=project_id)
                                    if i.role == "normal" and i.split == "train"]
    for bid in bases:
        img = vw_require(db, ImageAsset, bid, project_id, "Image")
        if img.role != "normal" or img.split != "train":
            raise HTTPException(400, "Generation sources must be normal training images (assign splits first)")
    if not bases:
        raise HTTPException(409, "No normal training images: upload normal images and assign splits")
    generator = vw.get_generator(body.generator)
    if generator.provenance().provider != "local_rules":
        if public_mode() and not body.base_image_ids:
            # Default sources on the public demo: a seeded subset that fits the paid-image cap (recorded on the batch).
            cap = max(1, get_settings().public_paid_images_per_batch // body.per_image)
            if len(bases) > cap:
                bases = sorted(random.Random(body.seed).sample(bases, cap))
        check_paid_images(db, len(bases) * body.per_image)
    batch = GenerationBatch(project_id=project_id, strategy=body.strategy,
                            spec_ids=[] if body.strategy == "random" else body.spec_ids, base_image_ids=bases,
                            per_image=body.per_image, seed=body.seed, generator=generator.provenance(),
                            created_by=actor)
    job = Job(project_id=project_id, type="vision.generate", subject_id=batch.id, created_by=actor, stage="Queued")
    batch.job_id = job.id
    db.put(batch)
    def generate(ctx):
        # Stage A runs inside generation; Stage B (Gemini plausibility screening) runs as ADK Workflow 4.
        counts = vw.run_generation(db, storage, None, generator, batch, ctx, gemini_screen=False)
        if body.gemini_screen:
            from ..services.agents.runtime import agent_model
            from ..services.agents.vision_workflows import run_plausibility_review

            if agent_model() is not None:
                ctx.update(stage="Gemini plausibility screening (ADK)", progress=0.96)
                counts["agent_review_run"] = run_plausibility_review(db, storage, project_id, batch.id, actor).id
        return counts

    get_runner().submit(db, job, generate)
    return db.get(GenerationBatch, batch.id) or batch


@router.get("/projects/{project_id}/generation-batches", response_model=list[GenerationBatch])
def list_batches(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return list(reversed(db.list(GenerationBatch, project_id=project_id)))


@router.get("/projects/{project_id}/generation-batches/{batch_id}/samples", response_model=list[SyntheticImage])
def list_samples(project_id: str, batch_id: str, status: str | None = None, db: Database = Depends(db_dep)):
    vw_require(db, GenerationBatch, batch_id, project_id, "Batch")
    return [s for s in db.list(SyntheticImage, parent_id=batch_id) if status is None or s.status == status]


@router.get("/projects/{project_id}/synthetic/{sample_id}/file")
def sample_file(project_id: str, sample_id: str, kind: Literal["image", "intended", "actual", "source"] = "image",
                db: Database = Depends(db_dep), storage: Storage = Depends(storage_dep)):
    s = vw_require(db, SyntheticImage, sample_id, project_id, "Sample")
    if kind == "source":
        uri = vw_require(db, ImageAsset, s.base_image_id, project_id, "Image").storage_uri
    else:
        uri = {"image": s.storage_uri, "intended": s.intended_mask_uri, "actual": s.actual_mask_uri}[kind]
    if not uri:
        raise HTTPException(404, "No such file")
    return Response(storage.load(uri), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


class SampleDecision(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str | None = None


@router.post("/projects/{project_id}/synthetic/{sample_id}/review", response_model=SyntheticImage)
def review_sample(project_id: str, sample_id: str, body: SampleDecision, db: Database = Depends(db_dep),
                  actor: str = Depends(actor_dep)):
    return vw.review_sample(db, vw_require(db, SyntheticImage, sample_id, project_id, "Sample"), body.decision,
                            body.reason, actor)


@router.post("/projects/{project_id}/generation-batches/{batch_id}/apply-policy")
def apply_policy(project_id: str, batch_id: str, policy: str = "structural_pass", db: Database = Depends(db_dep),
                 actor: str = Depends(actor_dep)):
    return vw.apply_policy(db, vw_require(db, GenerationBatch, batch_id, project_id, "Batch"), policy, actor)


# ---------------------------------------------------------------------------
# Datasets, models, evaluation, feedback
# ---------------------------------------------------------------------------


class DatasetCreate(BaseModel):
    approach: Literal["normal_only", "random", "fmea_guided", "fmea_types_random_location"]
    batch_ids: list[str] = []
    name: str = ""


@router.post("/projects/{project_id}/datasets", response_model=DatasetVersion, status_code=201)
def create_dataset(project_id: str, body: DatasetCreate, db: Database = Depends(db_dep),
                   storage: Storage = Depends(storage_dep), actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    approach = body.approach
    return vw.build_training_dataset(db, storage, project_id, approach, body.batch_ids,
                                     body.name or f"{approach} dataset", actor)


@router.get("/projects/{project_id}/datasets")
def list_datasets(project_id: str, db: Database = Depends(db_dep)) -> list[dict]:
    require_project(db, project_id)
    return [d.model_dump(mode="json", exclude={"items"}) | {
        "n_items": len(d.items), "n_synthetic": sum(i.kind == "synthetic" for i in d.items),
        "n_real_defects": sum(i.kind == "real" and i.label == 1 for i in d.items)}
        for d in reversed(db.list(DatasetVersion, project_id=project_id))]


class ModelCreate(BaseModel):
    dataset_version_id: str
    name: str = ""
    seed: int = 0
    config: dict = {}


@router.post("/projects/{project_id}/models", response_model=InspectionModel, status_code=201)
def create_model(project_id: str, body: ModelCreate, db: Database = Depends(db_dep),
                 storage: Storage = Depends(storage_dep), actor: str = Depends(actor_dep)):
    ds = vw_require(db, DatasetVersion, body.dataset_version_id, project_id, "Dataset")
    if ds.purpose == "real_test":
        raise HTTPException(400, "The held-out real test set can never be used for training")
    method = "patchcore_resnet18" if ds.purpose == "normal_only" else "patch_classifier_resnet18"
    if body.config.get("fusion_of"):
        if ds.purpose == "normal_only":
            raise HTTPException(400, "Fusion adapts a normal-only detector with a synthetic-data classifier")
        method = "fused_patchcore_classifier"
    model = InspectionModel(project_id=project_id, name=body.name or f"{ds.purpose} model", approach=ds.purpose,
                            method=method, dataset_version_id=ds.id, config=body.config, seed=body.seed)
    job = Job(project_id=project_id, type="vision.train", subject_id=model.id, created_by=actor, stage="Queued")
    model.job_id = job.id
    db.put(model)

    def run(ctx):
        try:
            return vw.train_model(db, storage, db.get(InspectionModel, model.id), ctx)
        except Exception as exc:
            failed = db.get(InspectionModel, model.id)
            failed.status, failed.error = "failed", f"{type(exc).__name__}: {str(exc)[:300]}"
            db.put(failed)
            raise

    get_runner().submit(db, job, run)
    return db.get(InspectionModel, model.id) or model


@router.get("/projects/{project_id}/models", response_model=list[InspectionModel])
def list_models(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return list(reversed(db.list(InspectionModel, project_id=project_id)))


class EvaluationCreate(BaseModel):
    model_ids: list[str]
    recall_target: float = 0.9


@router.post("/projects/{project_id}/evaluations", response_model=EvaluationRun, status_code=201)
def create_evaluation(project_id: str, body: EvaluationCreate, db: Database = Depends(db_dep),
                      storage: Storage = Depends(storage_dep), actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    if not body.model_ids:
        raise HTTPException(400, "Select at least one model")
    for mid in body.model_ids:
        if vw_require(db, InspectionModel, mid, project_id, "Model").status != "ready":
            raise HTTPException(409, "All selected models must be trained")
    test = vw.build_test_dataset(db, project_id, actor)
    run = EvaluationRun(project_id=project_id, model_ids=body.model_ids, test_dataset_version_id=test.id)
    job = Job(project_id=project_id, type="vision.evaluate", subject_id=run.id, created_by=actor, stage="Queued")
    run.job_id = job.id
    db.put(run)

    def go(ctx):
        try:
            result = vw.evaluate(db, storage, db.get(EvaluationRun, run.id), ctx, recall_target=body.recall_target)
            from ..services.agents.quality_workflows import run_performance_interpretation

            ctx.update(stage="Interpreting measured performance per failure mode (ADK)", progress=0.97)
            result["interpretation_run"] = run_performance_interpretation(db, project_id, run.id, actor).id
            return result
        except Exception as exc:
            failed = db.get(EvaluationRun, run.id)
            failed.status = "failed"
            failed.notes.append(f"{type(exc).__name__}: {str(exc)[:300]}")
            db.put(failed)
            raise

    get_runner().submit(db, job, go)
    return db.get(EvaluationRun, run.id) or run


@router.get("/projects/{project_id}/evaluations", response_model=list[EvaluationRun])
def list_evaluations(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return list(reversed(db.list(EvaluationRun, project_id=project_id)))


@router.get("/projects/{project_id}/inspection-feedback")
def list_feedback(project_id: str, db: Database = Depends(db_dep)) -> list[dict]:
    require_project(db, project_id)
    out = []
    for fb in reversed(db.list(InspectionFeedback, project_id=project_id)):
        fm = db.get(FMEARecord, fb.fmea_record_id)
        model = db.get(InspectionModel, fb.model_id)
        out.append(fb.model_dump(mode="json") | {"failure_mode": fm.failure_mode if fm else None,
                                                 "model_name": model.name if model else None,
                                                 "approach": model.approach if model else None})
    return out


class FeedbackReview(BaseModel):
    status: Literal["accepted", "dismissed"]
    note: str | None = None


@router.post("/projects/{project_id}/inspection-feedback/{feedback_id}/review", response_model=InspectionFeedback)
def review_feedback(project_id: str, feedback_id: str, body: FeedbackReview, db: Database = Depends(db_dep),
                    actor: str = Depends(actor_dep)):
    fb = vw_require(db, InspectionFeedback, feedback_id, project_id, "Feedback")
    fb.review_status, fb.reviewed_by, fb.review_note = body.status, actor, body.note
    db.put(fb)
    record_event(db, project_id, "feedback.reviewed", f"{fb.fmea_key}: inspection feedback {body.status}", actor=actor)
    return fb


@router.post("/projects/{project_id}/inspection-feedback/{feedback_id}/corrective-action",
             response_model=CorrectiveAction, status_code=201)
def feedback_action(project_id: str, feedback_id: str, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    fb = vw_require(db, InspectionFeedback, feedback_id, project_id, "Feedback")
    if fb.adequate is not False:
        raise HTTPException(409, "A corrective action is drafted only when measured performance is below target")
    if any(a.feedback_id == fb.id and a.status != "rejected" for a in db.list(CorrectiveAction, project_id=project_id)):
        raise HTTPException(409, "An open corrective action already exists for this feedback")
    from ..services.agents.quality_workflows import run_corrective_action

    _, ca = run_corrective_action(db, project_id, actor, feedback=fb)
    record_event(db, project_id, "action.generated", f"{fb.fmea_key}: corrective action drafted from inspection "
                                                     "performance", actor=actor, action_id=ca.id)
    return ca


# ---------------------------------------------------------------------------
# Inspection workspace
# ---------------------------------------------------------------------------


@router.post("/projects/{project_id}/inspections", response_model=InspectionResult, status_code=201)
async def run_inspection(project_id: str, model_id: str = Form(...), view_id: str = Form(...),
                         file: UploadFile = File(...), db: Database = Depends(db_dep),
                         storage: Storage = Depends(storage_dep), actor: str = Depends(actor_dep)):
    """Real-time inference on an uploaded image. The outcome is a triage suggestion, never a disposition."""
    require_project(db, project_id)
    vw_require(db, ImageView, view_id, project_id, "View")
    name, data = await _read_image(file)
    img = vw.add_image(db, storage, project_id, view_id, name, data, "inspection")
    return vw.inspect(db, storage, project_id, model_id, img)


@router.get("/projects/{project_id}/inspections", response_model=list[InspectionResult])
def list_inspections(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return list(reversed(db.list(InspectionResult, project_id=project_id)))[:200]


@router.get("/projects/{project_id}/inspections/{result_id}/heatmap")
def inspection_heatmap(project_id: str, result_id: str, db: Database = Depends(db_dep),
                       storage: Storage = Depends(storage_dep)):
    r = vw_require(db, InspectionResult, result_id, project_id, "Inspection")
    if not r.heatmap_uri:
        raise HTTPException(404, "No heatmap")
    return Response(storage.load(r.heatmap_uri), media_type="image/png", headers={"Cache-Control": "private"})


class InspectionDecision(BaseModel):
    decision: Literal["confirmed_defect", "no_defect", "uncertain"]
    note: str | None = None


@router.post("/projects/{project_id}/inspections/{result_id}/decision", response_model=InspectionResult)
def decide_inspection(project_id: str, result_id: str, body: InspectionDecision, db: Database = Depends(db_dep),
                      actor: str = Depends(actor_dep)):
    r = vw_require(db, InspectionResult, result_id, project_id, "Inspection")
    r.human_decision, r.human_note, r.decided_by = body.decision, body.note, actor
    if body.decision == "confirmed_defect":
        model = db.get(InspectionModel, r.model_id)
        r.draft_ncr = {"status": "draft (not issued)", "image_id": r.image_id, "model": model.name if model else None,
                       "score": r.score, "threshold": r.threshold, "confirmed_by": actor, "note": body.note,
                       "disposition": "to be decided by quality engineering per approved product rules"}
    db.put(r)
    record_event(db, project_id, "inspection.decided", f"Inspection {r.id}: {body.decision}", actor=actor)
    return r
