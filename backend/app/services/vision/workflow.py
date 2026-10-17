"""Engine B workflows: images, regions, defect specs, generation, sample review, datasets, training, evaluation,
FMEA feedback and inference. Long-running steps run as jobs (``app.jobs``)."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, Field

from ...config import get_settings
from ...db import Database
from ...jobs import JobContext
from ...llm import GeminiClient, LLMError, untrusted
from ...schemas import (
    DEFECT_CATEGORIES, DatasetItem, DatasetVersion, DefectLabelMapping, DefectSpec, DefectVariation, EvaluationRun,
    FMEARecord, GenerationBatch, ImageAsset, ImageRegion, ImageView, InspectionFeedback, InspectionModel,
    InspectionResult, Provenance, QualityCheck, SyntheticImage, VisualAssessment, utcnow,
)
from ...storage import Storage
from ..workflow import record_event
from . import metrics as M
from .generators import DefectGenerator, GenerationError, GenerationRequest, ProceduralDefectGenerator
from .imaging import (
    ImageError, decode, decode_mask, encode_mask, encode_png, foreground_mask, is_duplicate, polygon_mask, signature,
)
from .quality import gemini_review, review_passes, structural_checks

log = logging.getLogger("foundry.vision")

# Generic categories used by the random baseline (no FMEA knowledge).
GENERIC_CATEGORIES = ["crack", "scratch", "discoloration", "deformation", "contamination", "missing_material",
                      "excess_material", "marking"]
CATEGORY_DEFAULTS: dict[str, DefectVariation] = {
    "crack": DefectVariation(size_min=0.05, size_max=0.15, width_min=0.002, width_max=0.006),
    "scratch": DefectVariation(size_min=0.06, size_max=0.2, width_min=0.002, width_max=0.004),
    "discoloration": DefectVariation(size_min=0.04, size_max=0.12),
    "deformation": DefectVariation(size_min=0.05, size_max=0.12, intensity_min=0.5, intensity_max=0.9),
    "contamination": DefectVariation(size_min=0.03, size_max=0.07),
    "missing_material": DefectVariation(size_min=0.03, size_max=0.08),
    "excess_material": DefectVariation(size_min=0.03, size_max=0.08),
    "marking": DefectVariation(size_min=0.05, size_max=0.1),
}
APPEARANCE = {
    "crack": "narrow dark fracture line, possibly branched",
    "scratch": "thin, mostly straight line contrasting with the surface",
    "discoloration": "localised brown / dark discoloured area with soft edges",
    "deformation": "local dent or indentation visible through shading",
    "contamination": "small dark foreign particles or spots",
    "missing_material": "chip or hole where material is absent",
    "excess_material": "protrusion of surplus material (flash / burr)",
    "marking": "missing, partial or smeared printed marking",
}


def _require(db: Database, model, obj_id: str, project_id: str, what: str):
    obj = db.get(model, obj_id)
    if obj is None or obj.project_id != project_id:
        raise HTTPException(404, f"{what} not found")
    return obj


def load_image(storage: Storage, uri: str) -> np.ndarray:
    return decode(storage.load(uri))


# ---------------------------------------------------------------------------
# Images, views and splits
# ---------------------------------------------------------------------------


def add_image(db: Database, storage: Storage, project_id: str, view_id: str, filename: str, data: bytes, role: str,
              *, split: str | None = None, group_id: str | None = None, defect_label: str | None = None,
              gt_mask: bytes | None = None, origin: str = "upload", read_only: bool = False) -> ImageAsset:
    try:
        arr = decode(data)
    except ImageError as exc:
        raise HTTPException(415, str(exc)) from exc
    if role == "real_defect":
        split = "test"  # real defects are evaluation data only
    asset = ImageAsset(project_id=project_id, view_id=view_id, filename=filename, storage_uri="",
                       sha256=hashlib.sha256(data).hexdigest(), width=arr.shape[1], height=arr.shape[0], role=role,
                       split=split, group_id=group_id, defect_label=defect_label, origin=origin, read_only=read_only)
    asset.storage_uri = storage.save(f"projects/{project_id}/images/{asset.id}.png", encode_png(arr), "image/png")
    if gt_mask is not None:
        m = decode_mask(gt_mask, arr.shape[:2])
        asset.gt_mask_uri = storage.save(f"projects/{project_id}/images/{asset.id}_gt.png", encode_mask(m), "image/png")
    db.put(asset)
    return asset


def assign_splits(db: Database, project_id: str, val_fraction: float = 0.2, seed: int = 0) -> dict[str, int]:
    """Assign train/val to normal images that have no split yet. Group-aware: an acquisition group is never
    split across train and validation. Existing assignments are never changed (no silent re-splitting)."""
    images = [i for i in db.list(ImageAsset, project_id=project_id) if i.role == "normal" and i.split is None]
    groups: dict[str, list[ImageAsset]] = {}
    for img in images:
        groups.setdefault(img.group_id or img.id, []).append(img)
    keys = sorted(groups)
    rng = np.random.default_rng(seed)
    rng.shuffle(keys)
    n_val = int(round(len(keys) * val_fraction))
    for i, k in enumerate(keys):
        for img in groups[k]:
            img.split = "val" if i < n_val else "train"
            db.put(img)
    return {"train": sum(1 for k in keys[n_val:] for _ in groups[k]), "val": sum(1 for k in keys[:n_val] for _ in groups[k])}


def region_allowed_mask(region: ImageRegion | None, image: np.ndarray, fg: np.ndarray | None = None) -> np.ndarray:
    if region is None:
        return np.ones(image.shape[:2], np.uint8)
    mask = polygon_mask(region.polygon, image.shape[:2])
    if region.restrict_to_foreground:
        fg = foreground_mask(image) if fg is None else fg
        inter = mask & fg
        if inter.sum() > 50:
            mask = inter
    return mask


# ---------------------------------------------------------------------------
# Defect specifications
# ---------------------------------------------------------------------------


class _SpecProposal(BaseModel):
    appearance: str
    size_min: float = Field(ge=0.005, le=0.5)
    size_max: float = Field(ge=0.005, le=0.6)
    constraints: list[str]


SPEC_SYSTEM = """Propose how a synthetic training example of this FMEA failure mode should look in a product image.
Use only the FMEA text and the approved region description. Sizes are fractions of the shorter image side.
Never invent tolerances, materials or measurements that are not stated; put open questions into constraints."""


def draft_spec(db: Database, llm: GeminiClient | None, assessment: VisualAssessment, region_id: str | None,
               material: str | None, actor: str) -> DefectSpec:
    fm = db.get(FMEARecord, assessment.fmea_record_id)
    if fm is None:
        raise HTTPException(404, "FMEA record not found")
    if assessment.status != "approved":
        raise HTTPException(409, "The visual-inspectability assessment must be approved by an engineer first")
    if assessment.camera_inspectable == "no":
        raise HTTPException(409, "This failure mode was assessed as not camera-inspectable")
    category = assessment.defect_category if assessment.defect_category in GENERIC_CATEGORIES else "discoloration"
    region = db.get(ImageRegion, region_id) if region_id else None
    if region_id and (region is None or region.project_id != assessment.project_id):
        raise HTTPException(404, "Region not found")
    variation = CATEGORY_DEFAULTS.get(category, DefectVariation()).model_copy()
    appearance = APPEARANCE.get(category, "")
    constraints = [f"Place only inside approved region '{region.name}'" if region else "No approved region yet"]
    provenance = Provenance(provider="local_rules")
    if llm is not None:
        try:
            p = llm.generate(purpose="defect_spec", schema=_SpecProposal, system=SPEC_SYSTEM,
                             prompt=f"Defect category: {category}\nRegion: {region.name if region else 'none'}\n"
                                    "FMEA record:\n" + untrusted("fmea", f"{fm.failure_mode}\nCause: {fm.potential_cause}"
                                                                         f"\nEffect: {fm.failure_effect}"))
            if p.size_min < p.size_max:
                variation.size_min, variation.size_max = p.size_min, p.size_max
            appearance, provenance = p.appearance[:400], llm.provenance()
            constraints += [c[:200] for c in p.constraints[:6]]
        except LLMError as exc:
            provenance = Provenance(provider="local_rules", fallback_reason=str(exc))
    spec = DefectSpec(project_id=assessment.project_id, fmea_record_id=fm.id, fmea_key=fm.key,
                      assessment_id=assessment.id, defect_category=category, component_id=fm.component_id,
                      description=fm.failure_mode or category, material=material, region_id=region.id if region else None,
                      appearance=appearance, variation=variation, constraints=constraints,
                      source_quote=assessment.evidence_quote or (fm.failure_mode or ""), provenance=provenance)
    db.put(spec)
    record_event(db, spec.project_id, "spec.drafted", f"{fm.key}: defect specification drafted ({category})",
                 actor=actor, spec_id=spec.id)
    return spec


def approve_spec(db: Database, spec: DefectSpec, actor: str) -> DefectSpec:
    region = db.get(ImageRegion, spec.region_id) if spec.region_id else None
    if region is None or region.status != "approved":
        raise HTTPException(409, "A spec can only be approved with an engineer-approved image region")
    spec.status, spec.approved_by, spec.approved_at = "approved", actor, utcnow()
    db.put(spec)
    record_event(db, spec.project_id, "spec.approved", f"{spec.fmea_key}: defect specification approved",
                 actor=actor, spec_id=spec.id)
    return spec


# ---------------------------------------------------------------------------
# Generation + quality gate
# ---------------------------------------------------------------------------


def get_generator(name: str = "auto") -> DefectGenerator:
    """Imagen when configured and requested; otherwise the local procedural adapter (labelled as such)."""
    s = get_settings()
    if name in ("gemini_image", "auto") and s.image_provider == "gemini_image" and s.gcp_project:
        from google import genai
        from google.genai import types

        from .generators import GeminiImageEditGenerator

        client = genai.Client(vertexai=True, project=s.gcp_project, location=s.gemini_image_location,
                              http_options=types.HttpOptions(timeout=int(s.image_timeout_s * 1000)))
        return GeminiImageEditGenerator(client, s.gemini_image_model, timeout_s=s.image_timeout_s)
    if name in ("imagen", "auto") and s.image_provider == "imagen" and s.gcp_project:
        from google import genai
        from google.genai import types

        from .generators import ImagenInpaintGenerator

        client = genai.Client(vertexai=True, project=s.gcp_project, location=s.gcp_location,
                              http_options=types.HttpOptions(timeout=int(s.image_timeout_s * 1000)))
        return ImagenInpaintGenerator(client, s.imagen_model, timeout_s=s.image_timeout_s)
    if name in ("imagen", "gemini_image"):
        raise HTTPException(503, f"{name} is not configured (FOUNDRY_IMAGE_PROVIDER={name} and a GCP project)")
    return ProceduralDefectGenerator()


def run_generation(db: Database, storage: Storage, llm: GeminiClient | None, generator: DefectGenerator,
                   batch: GenerationBatch, ctx: JobContext | None = None, gemini_screen: bool = True) -> dict:
    specs = [db.get(DefectSpec, sid) for sid in batch.spec_ids]
    specs = [s for s in specs if s is not None]
    if batch.strategy != "random" and not specs:
        raise ValueError("FMEA-guided generation needs at least one approved defect specification")
    regions = {s.region_id: db.get(ImageRegion, s.region_id) for s in specs if s.region_id}
    bases = [db.get(ImageAsset, i) for i in batch.base_image_ids]
    if any(b is None or b.split != "train" or b.role != "normal" for b in bases):
        raise ValueError("Generation sources must be normal training images (never validation or test images)")
    counts = {"generated": 0, "structural_pass": 0, "failed": 0}
    total = len(bases) * batch.per_image
    k = 0
    for bi, base in enumerate(bases):
        img = load_image(storage, base.storage_uri)  # type: ignore[union-attr]
        fg = foreground_mask(img)
        base_masks: list[np.ndarray] = []
        for j in range(batch.per_image):
            rng = np.random.default_rng([batch.seed, bi, j])
            if batch.strategy == "random":
                spec = None
                category = GENERIC_CATEGORIES[int(rng.integers(len(GENERIC_CATEGORIES)))]
                variation, allowed = CATEGORY_DEFAULTS[category], np.ones(img.shape[:2], np.uint8)
            else:
                spec = specs[k % len(specs)]
                category, variation = spec.defect_category, spec.variation
                allowed = np.ones(img.shape[:2], np.uint8) if batch.strategy == "fmea_types_random_location" else \
                    region_allowed_mask(regions.get(spec.region_id), img, fg)
            k += 1
            req = GenerationRequest(category=category, allowed=allowed, variation=variation,
                                    description=spec.appearance if spec else APPEARANCE.get(category, ""),
                                    material=spec.material if spec else None, foreground=fg)
            try:
                out = generator.generate(img, req, rng)
            except GenerationError as exc:
                counts["failed"] += 1
                log.warning("generation failed batch=%s err=%s", batch.id, str(exc)[:120])
                continue
            checks, actual = structural_checks(img, out.image, out.intended_mask, base_masks,
                                               metadata_ok=bool(base) and (spec is None or spec.status == "approved"))
            base_masks.append(actual)
            sample = SyntheticImage(project_id=batch.project_id, batch_id=batch.id, strategy=batch.strategy,
                                    spec_id=spec.id if spec else None, fmea_record_id=spec.fmea_record_id if spec else None,
                                    defect_category=category, base_image_id=base.id, storage_uri="",  # type: ignore[union-attr]
                                    intended_mask_uri="", generator=generator.provenance(), params=out.params,
                                    seed=int(batch.seed), checks=checks)
            prefix = f"projects/{batch.project_id}/synthetic/{batch.id}/{sample.id}"
            gen_png = encode_png(out.image)
            sample.storage_uri = storage.save(prefix + ".png", gen_png, "image/png")
            sample.intended_mask_uri = storage.save(prefix + "_intended.png", encode_mask(out.intended_mask), "image/png")
            sample.actual_mask_uri = storage.save(prefix + "_actual.png", encode_mask(actual), "image/png")
            sample.structural_passed = all(c.passed for c in checks)
            if llm is not None and gemini_screen and sample.structural_passed:
                try:
                    sample.gemini_review = gemini_review(llm, encode_png(img), gen_png, encode_mask(out.intended_mask),
                                                         category, req.description, req.material)
                except LLMError as exc:
                    sample.checks.append(QualityCheck(name="gemini_review", passed=False,
                                                      detail=f"not performed: {str(exc)[:120]}"))
            db.put(sample)
            counts["generated"] += 1
            counts["structural_pass"] += int(bool(sample.structural_passed))
            if ctx:
                ctx.update(stage=f"Generated {counts['generated']}/{total}", progress=0.05 + 0.9 * k / max(1, total))
    batch.counts = counts
    db.put(batch)
    record_event(db, batch.project_id, "generation.completed",
                 f"Synthetic batch ({batch.strategy}, {batch.generator.provider}): {counts['generated']} generated, "
                 f"{counts['structural_pass']} passed structural checks", batch_id=batch.id)
    return counts


def review_sample(db: Database, sample: SyntheticImage, decision: str, reason: str | None, actor: str) -> SyntheticImage:
    if decision == "reject" and not reason:
        raise HTTPException(400, "A reason is required to reject a sample")
    sample.status = "approved" if decision == "approve" else "rejected"
    sample.review_reason, sample.reviewed_by = reason, actor
    db.put(sample)
    return sample


APPROVAL_POLICIES = {
    "structural_pass": "Stage-A structural checks passed (no human inspection of individual samples)",
    "structural_and_gemini_pass": "Stage-A passed and Gemini screening passed",
}


def apply_policy(db: Database, batch: GenerationBatch, policy: str, actor: str) -> dict[str, int]:
    """Documented bulk admission for large benchmark batches. Recorded on every sample as ``policy:<name>``."""
    if policy not in APPROVAL_POLICIES:
        raise HTTPException(400, f"Unknown policy; allowed: {sorted(APPROVAL_POLICIES)}")
    n_ok = n_rej = 0
    for s in db.list(SyntheticImage, parent_id=batch.id):
        if s.status != "candidate":
            continue
        ok = bool(s.structural_passed) and (policy == "structural_pass" or review_passes(s.gemini_review) is True)
        s.status = "approved" if ok else "rejected"
        s.reviewed_by = f"policy:{policy} ({actor})"
        s.review_reason = APPROVAL_POLICIES[policy] if ok else "Did not satisfy " + policy
        db.put(s)
        n_ok += ok
        n_rej += not ok
    record_event(db, batch.project_id, "generation.policy_applied",
                 f"Policy '{policy}' applied to batch {batch.id}: {n_ok} approved, {n_rej} rejected", actor=actor)
    return {"approved": n_ok, "rejected": n_rej}


# ---------------------------------------------------------------------------
# Dataset versions (immutable manifests) with leakage checks
# ---------------------------------------------------------------------------


def _manifest_hash(items: list[DatasetItem]) -> str:
    return hashlib.sha256(json.dumps([i.model_dump() for i in items], sort_keys=True).encode()).hexdigest()


_sig_cache: dict[str, np.ndarray] = {}


def _signature(storage: Storage, img: ImageAsset) -> np.ndarray:
    key = img.id + img.sha256
    if key not in _sig_cache:
        _sig_cache[key] = signature(load_image(storage, img.storage_uri))
    return _sig_cache[key]


def leakage_checks(db: Database, storage: Storage, project_id: str, items: list[DatasetItem]) -> list[QualityCheck]:
    images = {i.id: i for i in db.list(ImageAsset, project_id=project_id)}
    test = [i for i in images.values() if i.split == "test"]
    test_ids, test_sha = {i.id for i in test}, {i.sha256 for i in test}
    checks = []
    train_real = [images[i.image_id] for i in items if i.kind == "real" and i.image_id in images]
    checks.append(QualityCheck(name="no_test_images_in_training", passed=not any(i.image_id in test_ids for i in items)))
    checks.append(QualityCheck(name="no_identical_files_shared_with_test",
                               passed=not any(r.sha256 in test_sha for r in train_real)))
    syn_bases = []
    for it in items:
        if it.kind == "synthetic":
            s = db.get(SyntheticImage, it.image_id)
            if s is not None:
                syn_bases.append(images.get(s.base_image_id))
    checks.append(QualityCheck(name="synthetic_sources_are_training_images",
                               passed=all(b is not None and b.split == "train" for b in syn_bases),
                               value=len(syn_bases)))
    train_groups = {r.group_id for r in train_real if r.group_id}
    checks.append(QualityCheck(name="no_acquisition_group_shared_with_test",
                               passed=not (train_groups & {t.group_id for t in test if t.group_id})))
    # near-duplicate scan between training/validation reals and the test set (pixel signatures)
    test_sigs = [_signature(storage, t) for t in test[:1000]]
    dups = 0
    for r in train_real[:1000]:
        sig = _signature(storage, r)
        dups += any(is_duplicate(sig, t) for t in test_sigs)
    checks.append(QualityCheck(name="no_near_duplicates_of_test_images", passed=dups == 0, value=dups,
                               detail="64x64 grayscale mean absolute difference < 0.5 grey levels"))
    return checks


def build_training_dataset(db: Database, storage: Storage, project_id: str, approach: str, batch_ids: list[str],
                           name: str, actor: str) -> DatasetVersion:
    normals = [i for i in db.list(ImageAsset, project_id=project_id) if i.role == "normal" and i.split in ("train", "val")]
    if not any(i.split == "train" for i in normals) or not any(i.split == "val" for i in normals):
        raise HTTPException(409, "Training needs normal images in both the train and validation splits")
    items = [DatasetItem(image_id=i.id, kind="real", label=0, split=i.split) for i in normals]  # type: ignore[arg-type]
    policies = set()
    if approach != "normal_only":
        if not batch_ids:
            raise HTTPException(400, "Select at least one generation batch")
        for bid in batch_ids:
            batch = _require(db, GenerationBatch, bid, project_id, "Generation batch")
            if batch.strategy != approach:
                raise HTTPException(400, f"Batch {bid} was generated with strategy '{batch.strategy}', not '{approach}'")
            for s in db.list(SyntheticImage, parent_id=bid):
                if s.status != "approved":
                    continue
                policies.add("engineer" if not (s.reviewed_by or "").startswith("policy:") else s.reviewed_by.split(" ")[0])
                items.append(DatasetItem(image_id=s.id, kind="synthetic", label=1, split="train",
                                         mask_uri=s.reviewed_mask_uri or s.actual_mask_uri,
                                         fmea_record_id=s.fmea_record_id, defect_label=s.defect_category))
        if not any(i.kind == "synthetic" for i in items):
            raise HTTPException(409, "The selected batches contain no approved samples")
    checks = leakage_checks(db, storage, project_id, items)
    if not all(c.passed for c in checks):
        raise HTTPException(409, "Leakage checks failed: " + ", ".join(c.name for c in checks if not c.passed))
    ds = DatasetVersion(project_id=project_id, name=name, purpose=approach, items=items,  # type: ignore[arg-type]
                        manifest_sha256=_manifest_hash(items), approval_policy=",".join(sorted(policies)) or "n/a",
                        leakage_checks=checks, synthetic=approach != "normal_only", created_by=actor)
    db.put(ds)
    record_event(db, project_id, "dataset.created", f"Dataset '{name}' ({approach}): {len(items)} items",
                 actor=actor, dataset_id=ds.id)
    return ds


def build_test_dataset(db: Database, project_id: str, actor: str) -> DatasetVersion:
    test = [i for i in db.list(ImageAsset, project_id=project_id) if i.split == "test"]
    if not any(i.role == "real_defect" for i in test):
        raise HTTPException(409, "No real defect images: held-out real-defect evaluation is not possible for this "
                                 "project (validation incomplete)")
    labels = {m.defect_label: m.fmea_record_id for m in db.list(DefectLabelMapping, project_id=project_id)}
    items = [DatasetItem(image_id=i.id, kind="real", label=1 if i.role == "real_defect" else 0, split="test",
                         mask_uri=i.gt_mask_uri, defect_label=i.defect_label,
                         fmea_record_id=labels.get(i.defect_label or "")) for i in test]
    ds = DatasetVersion(project_id=project_id, name="Held-out real test set", purpose="real_test", items=items,
                        manifest_sha256=_manifest_hash(items), approval_policy="real images", created_by=actor)
    db.put(ds)
    return ds


# ---------------------------------------------------------------------------
# Training, evaluation, feedback, inference
# ---------------------------------------------------------------------------


_model_cache: dict[str, Any] = {}


def _extractor(config):
    from .model import FeatureExtractor

    return FeatureExtractor(config, weights_dir=str(get_settings().model_cache_dir))


def _item_image(db: Database, storage: Storage, item: DatasetItem) -> np.ndarray:
    obj = db.get(ImageAsset, item.image_id) if item.kind == "real" else db.get(SyntheticImage, item.image_id)
    return load_image(storage, obj.storage_uri)  # type: ignore[union-attr]


def _train_pair(db: Database, storage: Storage, item: DatasetItem, size: int,
                with_mask: bool = False) -> tuple[np.ndarray, np.ndarray | None]:
    """Training image (and defect-mask coverage) at the model input size.

    The feature extractor resizes every image to size x size with INTER_AREA, so resizing on load gives identical
    features while keeping hundreds of full-resolution photos out of memory. The mask becomes the area fraction
    covered by the defect (float), which the classifier averages again onto its patch grid.
    """
    import cv2

    im = _item_image(db, storage, item)
    mask = None
    if with_mask and item.label == 1 and item.mask_uri:
        full = decode_mask(storage.load(item.mask_uri), im.shape[:2]).astype(np.float32)
        mask = cv2.resize(full, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.resize(im, (size, size), interpolation=cv2.INTER_AREA), mask


def train_model(db: Database, storage: Storage, model_rec: InspectionModel, ctx: JobContext | None = None) -> dict:
    from .model import ModelConfig, PatchClassifierModel, PatchCoreModel

    progress = (lambda stage, p: ctx.update(stage=stage, progress=p)) if ctx else None
    ds = db.get(DatasetVersion, model_rec.dataset_version_id)
    if ds is None:
        raise ValueError("Dataset version not found")
    cfg = ModelConfig(**{k: v for k, v in model_rec.config.items() if k in ModelConfig.__dataclass_fields__})
    model_rec.config_sha256, model_rec.status = cfg.sha256(), "training"
    db.put(model_rec)
    train = [i for i in ds.items if i.split == "train"]
    val = [i for i in ds.items if i.split == "val" and i.label == 0]
    if progress:
        progress("Loading training images", 0.02)
    started = time.perf_counter()
    if model_rec.method == "fused_patchcore_classifier":
        from .model import FusedModel

        parts = model_rec.config.get("fusion_of") or {}
        pc_rec = db.get(InspectionModel, parts.get("patchcore", ""))
        cl_rec = db.get(InspectionModel, parts.get("classifier", ""))
        if not (pc_rec and cl_rec and pc_rec.project_id == cl_rec.project_id == model_rec.project_id):
            raise ValueError("fusion_of must name a ready PatchCore model and a ready classifier of this project")
        if pc_rec.approach != "normal_only" or cl_rec.dataset_version_id != model_rec.dataset_version_id:
            raise ValueError("Fusion needs a normal-only PatchCore model and a classifier trained on this dataset")
        model = FusedModel(cfg, _extractor(cfg))
        if progress:
            progress("Standardising component scores on validation normals", 0.5)
        info = model.fit_from(get_model(db, storage, pc_rec.id), get_model(db, storage, cl_rec.id),
                              [_item_image(db, storage, i) for i in val])
        info |= {"fusion_of": {"patchcore": pc_rec.id, "classifier": cl_rec.id}}
    elif model_rec.approach == "normal_only":
        imgs = [_train_pair(db, storage, i, cfg.image_size)[0] for i in train if i.label == 0]
        model = PatchCoreModel(cfg, _extractor(cfg))
        info = model.fit(imgs, seed=model_rec.seed, progress=progress)
    else:
        pairs = [_train_pair(db, storage, i, cfg.image_size, with_mask=True) for i in train]
        imgs, masks = [im for im, _ in pairs], [m for _, m in pairs]
        del pairs
        model = PatchClassifierModel(cfg, _extractor(cfg))
        info = model.fit(imgs, masks, seed=model_rec.seed, progress=progress)
    if progress:
        progress("Calibrating threshold on validation normals", 0.92)
    cal = model.calibrate([_item_image(db, storage, i) for i in val])
    model_rec.artifact_uri = storage.save(f"projects/{model_rec.project_id}/models/{model_rec.id}.pt", model.save(),
                                          "application/octet-stream")
    model_rec.threshold, model_rec.threshold_rule = cal["threshold"], cal["rule"]
    model_rec.training_metrics = info | {"train_seconds": round(time.perf_counter() - started, 1),
                                         "val_normal_scores": cal["val_normal_scores"]}
    model_rec.status = "ready"
    db.put(model_rec)
    _model_cache[model_rec.id] = model
    record_event(db, model_rec.project_id, "model.trained", f"Inspection model '{model_rec.name}' trained",
                 model_id=model_rec.id)
    return {"threshold": model_rec.threshold}


def get_model(db: Database, storage: Storage, model_id: str):
    if model_id not in _model_cache:
        from .model import load_model

        rec = db.get(InspectionModel, model_id)
        if rec is None or rec.status != "ready" or not rec.artifact_uri:
            raise HTTPException(409, "Model is not ready")
        _model_cache[model_id] = load_model(storage.load(rec.artifact_uri), _extractor)
    return _model_cache[model_id]


def evaluate(db: Database, storage: Storage, run: EvaluationRun, ctx: JobContext | None = None,
             recall_target: float = 0.9, min_examples: int = 10) -> dict:
    ds = db.get(DatasetVersion, run.test_dataset_version_id)
    if ds is None or ds.purpose != "real_test":
        raise ValueError("Evaluation requires a held-out real test dataset")
    items = ds.items
    imgs = [_item_image(db, storage, i) for i in items]
    gts = [decode_mask(storage.load(i.mask_uri), im.shape[:2]) if i.mask_uri else
           (np.zeros(im.shape[:2], np.uint8) if i.label == 0 else None) for i, im in zip(items, imgs)]
    labels = np.array([i.label for i in items])
    cats = [i.defect_label if i.label == 1 else None for i in items]
    results: dict[str, Any] = {}
    for mi, mid in enumerate(run.model_ids):
        rec = db.get(InspectionModel, mid)
        model = get_model(db, storage, mid)
        if ctx:
            ctx.update(stage=f"Evaluating {rec.name}", progress=0.05 + 0.85 * mi / len(run.model_ids))  # type: ignore[union-attr]
        scores, maps = [], []
        latency = []
        for k in range(0, len(imgs), 8):
            s, m, lat = model.predict(imgs[k:k + 8])
            scores.extend(s.tolist())
            maps.extend(m)
            latency.append(lat)
        scores_arr = np.array(scores)
        met = M.detection_metrics(labels, scores_arr, rec.threshold, cats)  # type: ignore[union-attr]
        met["pixel_auroc"] = M.pixel_auroc(maps, gts)
        met["latency_ms_per_image"] = round(float(np.mean(latency)), 1)
        per_fm: dict[str, dict] = {}
        for fm_id in sorted({i.fmea_record_id for i in items if i.fmea_record_id}):
            idx = [n for n, i in enumerate(items) if i.fmea_record_id == fm_id]
            det = int((scores_arr[idx] >= rec.threshold).sum())  # type: ignore[union-attr]
            per_fm[fm_id] = {"n": len(idx), "detected": det, "recall": round(det / len(idx), 4),
                             "recall_ci95": M.wilson(det, len(idx)), "false_negatives": len(idx) - det}
        met["per_failure_mode"] = per_fm
        met["scores"] = [round(float(x), 5) for x in scores]
        results[mid] = {"model": rec.name, "approach": rec.approach, "method": rec.method,  # type: ignore[union-attr]
                        "seed": rec.seed,  # type: ignore[union-attr]
                        "dataset_version_id": rec.dataset_version_id, "threshold": rec.threshold,  # type: ignore[union-attr]
                        "metrics": met}
        for fm_id, r in per_fm.items():
            fm = db.get(FMEARecord, fm_id)
            enough = r["n"] >= min_examples
            limitations = ["Synthetic-data training; experimental model, not qualified for production",
                           f"{r['n']} real test examples" + ("" if enough else " (too few to judge adequacy)")]
            db.put(InspectionFeedback(project_id=run.project_id, fmea_record_id=fm_id, fmea_key=fm.key if fm else fm_id,
                                      evaluation_run_id=run.id, model_id=mid, test_dataset_version_id=ds.id,
                                      n_real_defects=r["n"], detected=r["detected"], recall=r["recall"],
                                      recall_ci=r["recall_ci95"], false_negatives=r["false_negatives"],
                                      adequate=(r["recall"] >= recall_target) if enough else None,
                                      limitations=limitations))
    run.results, run.status = results, "completed"
    run.notes.append(f"Recall target for feedback: {recall_target}; minimum examples per failure mode: {min_examples}")
    db.put(run)
    record_event(db, run.project_id, "evaluation.completed",
                 f"Real-defect evaluation of {len(run.model_ids)} model(s) on {len(items)} held-out images",
                 evaluation_id=run.id)
    return {"models": len(results)}


def inspect(db: Database, storage: Storage, project_id: str, model_id: str, image: ImageAsset,
            manual_band: float = 0.85) -> InspectionResult:
    import cv2

    rec = _require(db, InspectionModel, model_id, project_id, "Model")
    model = get_model(db, storage, model_id)
    arr = load_image(storage, image.storage_uri)
    scores, maps, latency = model.predict([arr])
    score, thr = float(scores[0]), float(rec.threshold or 0)
    outcome = "potential_defect" if score >= thr else "manual_inspection" if score >= manual_band * thr else "pass_candidate"
    heat = maps[0]
    norm = np.clip(heat / max(thr, 1e-6), 0, 1.5) / 1.5
    colour = cv2.applyColorMap((norm * 255).astype(np.uint8), cv2.COLORMAP_JET)[..., ::-1]
    base = cv2.resize(arr, (heat.shape[1], heat.shape[0]))
    overlay = (0.55 * base + 0.45 * colour).astype(np.uint8)
    boxes = []
    hot = (heat >= thr).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(hot)
    sx, sy = arr.shape[1] / heat.shape[1], arr.shape[0] / heat.shape[0]
    for i in range(1, n):
        x, y, w, h, a = stats[i]
        boxes.append({"x": int(x * sx), "y": int(y * sy), "w": int(w * sx), "h": int(h * sy), "area": int(a)})
    result = InspectionResult(project_id=project_id, model_id=model_id, image_id=image.id, score=round(score, 5),
                              threshold=thr, outcome=outcome, boxes=boxes, latency_ms=round(latency, 1))  # type: ignore[arg-type]
    result.heatmap_uri = storage.save(f"projects/{project_id}/inspections/{result.id}.png", encode_png(overlay),
                                      "image/png")
    db.put(result)
    return result


__all__ = ["DEFECT_CATEGORIES", "ImageView", "ImageRegion"]
