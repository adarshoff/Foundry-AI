"""Engine B: imaging, generation, quality gate, leakage control, training, evaluation, feedback and inference.

Uses a tiny deterministic synthetic "product" and the offline untrained backbone (no downloads). These tests verify
the pipeline mechanics and safeguards; measured detection performance comes from scripts/run_vision_benchmark.py.
"""

from __future__ import annotations

import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.schemas import DefectVariation
from app.services.vision import metrics as M
from app.services.vision.generators import (
    GenerationError, GenerationRequest, ImagenInpaintGenerator, ProceduralDefectGenerator,
)
from app.services.vision.imaging import (
    decode, diff_mask, encode_png, foreground_mask, is_duplicate, polygon_mask, signature,
)
from app.services.vision.quality import structural_checks
from conftest import DOOR

client = TestClient(app)
H = {"X-User": "Quality Engineer"}
TINY = {"backbone": "resnet18_untrained", "epochs": 2, "image_size": 96}
PART = [(0.2, 0.35), (0.8, 0.35), (0.8, 0.65), (0.2, 0.65)]


def product(seed: int, size: int = 128, crack: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Light background with a dark rectangular part; optional real 'crack'. Returns (image, defect mask)."""
    rng = np.random.default_rng(seed)
    img = np.full((size, size, 3), 205, np.uint8)
    y0, y1, x0, x1 = int(size * 0.35), int(size * 0.65), int(size * 0.2), int(size * 0.8)
    img[y0:y1, x0:x1] = (150, 60, 40)
    img = np.clip(img.astype(np.int16) + rng.normal(0, 3, img.shape), 0, 255).astype(np.uint8)
    mask = np.zeros((size, size), np.uint8)
    if crack:
        import cv2

        cx = int(rng.integers(x0 + 10, x1 - 10))
        cv2.line(img, (cx, y0 + 4), (cx + 6, y1 - 4), (20, 10, 10), 2)
        cv2.line(mask, (cx, y0 + 4), (cx + 6, y1 - 4), 1, 2)
    return img, mask


def png(arr: np.ndarray) -> bytes:
    return encode_png(arr)


# ---------------------------------------------------------------------------
# Unit level
# ---------------------------------------------------------------------------


def test_imaging_foreground_region_and_difference():
    img, _ = product(0)
    fg = foreground_mask(img)
    assert 0.12 < fg.mean() < 0.25  # the part, not the background
    region = polygon_mask(PART, img.shape[:2])
    assert (fg & region).sum() / fg.sum() > 0.9
    changed = img.copy()
    changed[60:64, 60:64] = 0
    d = diff_mask(img, changed)
    assert d[60:64, 60:64].all() and d.sum() < 60
    assert is_duplicate(signature(img), signature(img)) and not is_duplicate(signature(img), signature(product(5)[0] * 0))


def test_decode_rejects_corrupt_images():
    from app.services.vision.imaging import ImageError

    with pytest.raises(ImageError):
        decode(b"\x89PNG\r\n\x1a\nnot an image")


@pytest.mark.parametrize("category", ["crack", "scratch", "discoloration", "deformation", "contamination",
                                      "missing_material", "excess_material", "marking"])
def test_procedural_generator_stays_in_region_and_is_reproducible(category):
    img, _ = product(1)
    fg = foreground_mask(img)
    allowed = polygon_mask(PART, img.shape[:2]) & fg
    gen = ProceduralDefectGenerator()
    req = GenerationRequest(category, allowed, DefectVariation(size_min=0.15, size_max=0.25), foreground=fg)
    a = gen.generate(img, req, np.random.default_rng(7))
    b = gen.generate(img, req, np.random.default_rng(7))
    assert np.array_equal(a.image, b.image)  # deterministic per seed
    actual = diff_mask(img, a.image)
    import cv2

    outside = actual & (1 - cv2.dilate(a.intended_mask, np.ones((15, 15), np.uint8)))
    assert outside.sum() == 0
    assert gen.provenance().provider == "local_rules"


def test_quality_gate_flags_out_of_region_changes_and_duplicates():
    img, _ = product(2)
    gen = ProceduralDefectGenerator()
    allowed = polygon_mask(PART, img.shape[:2])
    out = gen.generate(img, GenerationRequest("crack", allowed, DefectVariation(size_min=0.2, size_max=0.3)),
                       np.random.default_rng(0))
    checks, actual = structural_checks(img, out.image, out.intended_mask, [])
    assert all(c.passed for c in checks), [c for c in checks if not c.passed]
    bad = out.image.copy()
    bad[:20, :20] = 0  # background tampering outside the requested region
    checks, _ = structural_checks(img, bad, out.intended_mask, [])
    assert not {c.name: c for c in checks}["change_outside_region"].passed
    checks, _ = structural_checks(img, out.image, out.intended_mask, [actual])
    assert not {c.name: c for c in checks}["near_duplicate"].passed
    unchanged, _ = structural_checks(img, img.copy(), out.intended_mask, [])
    assert not {c.name: c for c in unchanged}["visible_change"].passed


class _FakeImagenModels:
    def __init__(self, result):
        self.result, self.calls = result, []

    def edit_image(self, *, model, prompt, reference_images, config):
        self.calls.append((model, prompt, reference_images, config))
        if isinstance(self.result, Exception):
            raise self.result

        class R:
            pass

        r = R()
        g = R()
        g.image = R()
        g.image.image_bytes = self.result
        r.generated_images = [g] if self.result else []
        return r


class _FakeImagenClient:
    def __init__(self, result):
        self.models = _FakeImagenModels(result)


def test_imagen_adapter_sends_mask_insertion_request_and_restores_resolution():
    from google.genai import types

    img, _ = product(3)
    bigger = np.array(Image.fromarray(img).resize((256, 256)))
    client_ = _FakeImagenClient(png(bigger))
    gen = ImagenInpaintGenerator(client_, "imagen-3.0-capability-001", max_retries=0)
    req = GenerationRequest("crack", polygon_mask(PART, img.shape[:2]), DefectVariation(), description="hairline crack")
    out = gen.generate(img, req, np.random.default_rng(0))
    model, prompt, refs, config = client_.models.calls[0]
    assert model == "imagen-3.0-capability-001" and "crack" in prompt and "hairline crack" in prompt
    assert config.edit_mode == types.EditMode.EDIT_MODE_INPAINT_INSERTION
    assert refs[1].config.mask_mode == types.MaskReferenceMode.MASK_MODE_USER_PROVIDED
    assert out.image.shape == img.shape and out.params["resized_to_source"]
    assert out.intended_mask.sum() > 0 and gen.provenance().provider == "imagen"
    with pytest.raises(GenerationError):
        ImagenInpaintGenerator(_FakeImagenClient(None), "m", max_retries=0).generate(img, req, np.random.default_rng(0))

    class Denied(Exception):
        code = 403

    with pytest.raises(GenerationError, match="Denied"):
        ImagenInpaintGenerator(_FakeImagenClient(Denied("billing")), "m", max_retries=2).generate(
            img, req, np.random.default_rng(0))


def test_metrics_arithmetic_and_intervals():
    labels = np.array([1, 1, 1, 1, 0, 0, 0, 0])
    scores = np.array([0.9, 0.8, 0.4, 0.7, 0.1, 0.5, 0.2, 0.3])
    m = M.detection_metrics(labels, scores, 0.45, ["crack", "crack", "poke", "poke", None, None, None, None])
    assert (m["tp"], m["fn"], m["fp"], m["tn"]) == (3, 1, 1, 3)
    assert m["recall"] == 0.75 and m["false_reject_rate"] == 0.25 and m["precision"] == 0.75
    assert m["per_category"]["poke"] == {"n": 2, "detected": 1, "recall": 0.5, "recall_ci95": M.wilson(1, 2),
                                         "false_negatives": 1}
    lo, hi = M.wilson(3, 4)
    assert lo < 0.75 < hi
    assert m["image_auroc"] == 0.9375
    assert M.wilson(0, 0) is None


# ---------------------------------------------------------------------------
# End to end on a user project (generic API, no sample-specific code)
# ---------------------------------------------------------------------------


def _upload_image(pid, view, arr, role="normal", mask=None, label=None, holdout=False):
    files = {"file": ("img.png", png(arr), "image/png")}
    if mask is not None:
        files["gt_mask"] = ("mask.png", png((mask * 255).astype(np.uint8)), "image/png")
    data = {"view_id": view, "role": role, "holdout": str(holdout).lower()}
    if label:
        data["defect_label"] = label
    r = client.post(f"/api/projects/{pid}/images", files=files, data=data, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def _job_ok(pid, job_id):
    job = client.get(f"/api/projects/{pid}/jobs/{job_id}").json()
    assert job["status"] == "succeeded", job
    return job


def test_end_to_end_fmea_to_inspection_feedback():
    pid = client.post("/api/projects", json={"name": "Moulded part line"}, headers=H).json()["id"]
    fmea = client.post(f"/api/projects/{pid}/documents", headers=H, data={"kind": "fmea"},
                       files={"file": ("pfmea.xlsx", (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes(),
                                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}).json()
    cp = client.post(f"/api/projects/{pid}/documents", headers=H, data={"kind": "control_plan"},
                     files={"file": ("cp.pdf", (DOOR / "ControlPlan_DoorHandle_DH2210_RevA.pdf").read_bytes(),
                                     "application/pdf")}).json()
    run = client.post(f"/api/projects/{pid}/audits", headers=H,
                      json={"fmea_document_id": fmea["id"], "control_plan_document_id": cp["id"]}).json()
    crack = next(a for a in client.get(f"/api/projects/{pid}/visual-assessments").json() if a["fmea_key"] == "DH-01")

    view = client.post(f"/api/projects/{pid}/views", json={"name": "Fixture top camera"}, headers=H).json()["id"]
    for s in range(12):
        _upload_image(pid, view, product(100 + s)[0])
    for s in range(3):
        _upload_image(pid, view, product(200 + s)[0], holdout=True)
    for s in range(4):
        img, mask = product(300 + s, crack=True)
        _upload_image(pid, view, img, role="real_defect", mask=mask, label="crack")
    split = client.post(f"/api/projects/{pid}/images/assign-splits", params={"val_fraction": 0.25}, headers=H).json()
    assert split == {"train": 9, "val": 3}

    # Region and spec gating: nothing is generated from unapproved knowledge.
    region = client.post(f"/api/projects/{pid}/regions", headers=H, json={
        "view_id": view, "name": "Part body", "polygon": PART, "fmea_record_ids": [crack["fmea_record_id"]]}).json()
    r = client.post(f"/api/projects/{pid}/specs", headers=H, json={"assessment_id": crack["id"], "region_id": region["id"]})
    assert r.status_code == 409  # assessment not yet approved
    client.post(f"/api/projects/{pid}/visual-assessments/{crack['id']}/review", headers=H, json={"decision": "approve"})
    spec = client.post(f"/api/projects/{pid}/specs", headers=H,
                       json={"assessment_id": crack["id"], "region_id": region["id"], "material": "PA6-GF30"}).json()
    assert spec["fmea_record_id"] == crack["fmea_record_id"] and spec["defect_category"] == "crack"
    assert client.post(f"/api/projects/{pid}/specs/{spec['id']}/approve", headers=H).status_code == 409  # region
    client.post(f"/api/projects/{pid}/regions/{region['id']}/approve", headers=H)
    spec = client.patch(f"/api/projects/{pid}/specs/{spec['id']}", headers=H, json={
        "variation": {"size_min": 0.15, "size_max": 0.25, "width_min": 0.01, "width_max": 0.02,
                      "intensity_min": 0.6, "intensity_max": 0.9, "count_min": 1, "count_max": 1}}).json()
    spec = client.post(f"/api/projects/{pid}/specs/{spec['id']}/approve", headers=H).json()
    assert spec["status"] == "approved" and spec["provenance"]["provider"] == "engineer"

    # Test images can never be generation sources.
    test_img = next(i for i in client.get(f"/api/projects/{pid}/images", params={"split": "test"}).json())
    r = client.post(f"/api/projects/{pid}/generation-batches", headers=H,
                    json={"strategy": "fmea_guided", "spec_ids": [spec["id"]], "base_image_ids": [test_img["id"]]})
    assert r.status_code == 400

    batches = {}
    for strategy in ("fmea_guided", "random"):
        b = client.post(f"/api/projects/{pid}/generation-batches", headers=H, json={
            "strategy": strategy, "spec_ids": [spec["id"]], "per_image": 2, "seed": 1, "generator": "local"}).json()
        _job_ok(pid, b["job_id"])
        batches[strategy] = b
    samples = client.get(f"/api/projects/{pid}/generation-batches/{batches['fmea_guided']['id']}/samples").json()
    assert len(samples) == 18
    s0 = samples[0]
    assert s0["fmea_record_id"] == crack["fmea_record_id"] and s0["spec_id"] == spec["id"]
    assert s0["generator"]["provider"] == "local_rules" and s0["intended_mask_uri"] and s0["actual_mask_uri"]
    assert client.get(f"/api/projects/{pid}/synthetic/{s0['id']}/file", params={"kind": "actual"}).status_code == 200
    rnd = client.get(f"/api/projects/{pid}/generation-batches/{batches['random']['id']}/samples").json()
    assert all(x["fmea_record_id"] is None and x["spec_id"] is None for x in rnd)  # baseline has no FMEA knowledge

    # Engineer review (stage C) and the documented bulk policy.
    assert client.post(f"/api/projects/{pid}/synthetic/{s0['id']}/review", headers=H,
                       json={"decision": "reject"}).status_code == 400  # reason required
    client.post(f"/api/projects/{pid}/synthetic/{s0['id']}/review", headers=H,
                json={"decision": "reject", "reason": "defect too faint"})
    for b in batches.values():
        res = client.post(f"/api/projects/{pid}/generation-batches/{b['id']}/apply-policy", headers=H).json()
        assert res["approved"] > 0
    after = {x["id"]: x for x in client.get(
        f"/api/projects/{pid}/generation-batches/{batches['fmea_guided']['id']}/samples").json()}
    assert after[s0["id"]]["status"] == "rejected" and after[s0["id"]]["reviewed_by"] == "Quality Engineer"
    assert any(x["reviewed_by"].startswith("policy:structural_pass") for x in after.values())

    # Datasets: immutable manifests with leakage checks.
    datasets = {}
    for approach, bids in (("normal_only", []), ("fmea_guided", [batches["fmea_guided"]["id"]]),
                           ("random", [batches["random"]["id"]])):
        r = client.post(f"/api/projects/{pid}/datasets", headers=H, json={"approach": approach, "batch_ids": bids})
        assert r.status_code == 201, r.text
        datasets[approach] = r.json()
        assert all(c["passed"] for c in r.json()["leakage_checks"])
        assert len(r.json()["manifest_sha256"]) == 64
    assert client.post(f"/api/projects/{pid}/datasets", headers=H, json={
        "approach": "random", "batch_ids": [batches["fmea_guided"]["id"]]}).status_code == 400  # strategy mismatch

    models = {}
    for approach, ds in datasets.items():
        m = client.post(f"/api/projects/{pid}/models", headers=H,
                        json={"dataset_version_id": ds["id"], "config": TINY, "seed": 0}).json()
        _job_ok(pid, m["job_id"])
        models[approach] = next(x for x in client.get(f"/api/projects/{pid}/models").json() if x["id"] == m["id"])
        assert models[approach]["status"] == "ready" and models[approach]["threshold"] is not None
        assert "quantile 0.95" in models[approach]["threshold_rule"]
    assert models["normal_only"]["method"] == "patchcore_resnet18"
    assert models["fmea_guided"]["method"] == "patch_classifier_resnet18"
    # Fused variant: the normal-only detector adapted with the FMEA-guided classifier.
    bad = client.post(f"/api/projects/{pid}/models", headers=H, json={
        "dataset_version_id": datasets["normal_only"]["id"],
        "config": TINY | {"fusion_of": {"patchcore": models["normal_only"]["id"], "classifier": models["fmea_guided"]["id"]}}})
    assert bad.status_code == 400
    f = client.post(f"/api/projects/{pid}/models", headers=H, json={
        "dataset_version_id": datasets["fmea_guided"]["id"],
        "config": TINY | {"fusion_of": {"patchcore": models["normal_only"]["id"], "classifier": models["fmea_guided"]["id"]}}}).json()
    _job_ok(pid, f["job_id"])
    f = next(x for x in client.get(f"/api/projects/{pid}/models").json() if x["id"] == f["id"])
    assert f["method"] == "fused_patchcore_classifier" and f["status"] == "ready"
    assert f["training_metrics"]["fusion_of"]["classifier"] == models["fmea_guided"]["id"]
    models["fused"] = f
    wrong = client.post(f"/api/projects/{pid}/models", headers=H, json={
        "dataset_version_id": datasets["random"]["id"],
        "config": TINY | {"fusion_of": {"patchcore": models["normal_only"]["id"], "classifier": models["fmea_guided"]["id"]}}}).json()
    assert client.get(f"/api/projects/{pid}/jobs/{wrong['job_id']}").json()["status"] == "failed"  # dataset mismatch

    ev = client.post(f"/api/projects/{pid}/evaluations", headers=H,
                     json={"model_ids": [m["id"] for m in models.values()], "recall_target": 0.99}).json()
    assert len(ev["model_ids"]) == 4
    _job_ok(pid, ev["job_id"])
    ev = client.get(f"/api/projects/{pid}/evaluations").json()[0]
    assert ev["status"] == "completed"
    met = ev["results"][models["fmea_guided"]["id"]]["metrics"]
    assert met["n_defect"] == 4 and met["n_normal"] == 3
    assert met["recall"] is not None and met["pixel_auroc"] is not None
    assert set(met["per_failure_mode"]) == set()  # no label -> failure-mode mapping approved for this project

    # Feedback requires an explicit label mapping; without it, nothing is linked to the FMEA.
    assert client.get(f"/api/projects/{pid}/inspection-feedback").json() == []

    # Real-time inspection with a human decision and a draft (not issued) NCR.
    img, _ = product(400, crack=True)
    r = client.post(f"/api/projects/{pid}/inspections", headers=H,
                    data={"model_id": models["normal_only"]["id"], "view_id": view},
                    files={"file": ("new.png", png(img), "image/png")})
    assert r.status_code == 201, r.text
    insp = r.json()
    assert insp["outcome"] in ("pass_candidate", "manual_inspection", "potential_defect") and insp["latency_ms"] > 0
    assert client.get(f"/api/projects/{pid}/inspections/{insp['id']}/heatmap").status_code == 200
    dec = client.post(f"/api/projects/{pid}/inspections/{insp['id']}/decision", headers=H,
                      json={"decision": "confirmed_defect", "note": "crack at joint"}).json()
    assert dec["draft_ncr"]["status"] == "draft (not issued)"
    assert "quality engineering" in dec["draft_ncr"]["disposition"]
    assert run["counts"]["total"] == 8

    # Knowledge graph: FMEA failure mode -> defect spec -> dataset -> model, all from stored ids.
    g = client.get(f"/api/projects/{pid}/graph").json()
    nodes = {n["id"]: n for n in g["nodes"]}
    edges = {(e["source"], e["target"]): e["type"] for e in g["edges"]}
    fm_node = f"fm:{crack['fmea_record_id']}"
    assert edges[(fm_node, f"spec:{spec['id']}")] == "specified_as"
    assert edges[(f"spec:{spec['id']}", f"ds:{datasets['fmea_guided']['id']}")] == "generated_into"
    assert edges[(f"ds:{datasets['fmea_guided']['id']}", f"mdl:{models['fmea_guided']['id']}")] == "trained"
    assert f"ds:{datasets['random']['id']}" not in nodes  # random baseline carries no FMEA link: not connected


def test_feedback_links_real_defect_performance_to_failure_mode_and_drafts_action(isolated):
    """Label mapping -> per-failure-mode recall -> InspectionFeedback -> corrective action on the audit finding."""
    from app.schemas import DefectLabelMapping, FMEARecord

    pid = client.post("/api/projects", json={"name": "Feedback"}, headers=H).json()["id"]
    f = client.post(f"/api/projects/{pid}/documents", headers=H, data={"kind": "fmea"},
                    files={"file": ("p.xlsx", (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes(),
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}).json()
    c = client.post(f"/api/projects/{pid}/documents", headers=H, data={"kind": "control_plan"},
                    files={"file": ("c.pdf", (DOOR / "ControlPlan_DoorHandle_DH2210_RevA.pdf").read_bytes(),
                                    "application/pdf")}).json()
    client.post(f"/api/projects/{pid}/audits", headers=H,
                json={"fmea_document_id": f["id"], "control_plan_document_id": c["id"]})
    fm = next(r for r in isolated.list(FMEARecord, project_id=pid) if r.record_id == "DH-01")
    isolated.put(DefectLabelMapping(project_id=pid, defect_label="crack", fmea_record_id=fm.id, approved_by="QE"))
    view = client.post(f"/api/projects/{pid}/views", json={"name": "v"}, headers=H).json()["id"]
    for s in range(8):
        _upload_image(pid, view, product(10 + s)[0])
    for s in range(2):
        _upload_image(pid, view, product(30 + s)[0], holdout=True)
    for s in range(10):
        img, mask = product(50 + s, crack=True)
        _upload_image(pid, view, img, role="real_defect", mask=mask, label="crack")
    client.post(f"/api/projects/{pid}/images/assign-splits", headers=H)
    ds = client.post(f"/api/projects/{pid}/datasets", headers=H, json={"approach": "normal_only"}).json()
    m = client.post(f"/api/projects/{pid}/models", headers=H,
                    json={"dataset_version_id": ds["id"], "config": TINY}).json()
    ev = client.post(f"/api/projects/{pid}/evaluations", headers=H,
                     json={"model_ids": [m["id"]], "recall_target": 1.01}).json()  # unreachable target -> inadequate
    _job_ok(pid, ev["job_id"])
    [fb] = client.get(f"/api/projects/{pid}/inspection-feedback").json()
    assert fb["fmea_key"] == "DH-01" and fb["n_real_defects"] == 10 and fb["adequate"] is False
    assert fb["failure_mode"] == "Crack at the thin mounting joint near the handle base"
    ca = client.post(f"/api/projects/{pid}/inspection-feedback/{fb['id']}/corrective-action", headers=H)
    assert ca.status_code == 201, ca.text
    ca = ca.json()
    assert ca["fmea_key"] == "DH-01" and ca["status"] == "draft"
    assert "not changed by Foundry" in " ".join(ca["current"]["requires_engineering_confirmation"])
    assert ca["validation"]["passed"], ca["validation"]  # every number is backed by the measured evidence
    reviewed = client.post(f"/api/projects/{pid}/inspection-feedback/{fb['id']}/review", headers=H,
                           json={"status": "accepted", "note": "review detection rating"}).json()
    assert reviewed["review_status"] == "accepted"
    g = client.get(f"/api/projects/{pid}/graph").json()
    edges = {(e["source"], e["target"]): e["type"] for e in g["edges"]}
    assert edges[(f"fm:{fm.id}", f"fb:{fb['id']}")] == "measured_by"


def test_real_test_set_cannot_train_and_missing_real_defects_are_reported():
    pid = client.post("/api/projects", json={"name": "No defects yet"}, headers=H).json()["id"]
    view = client.post(f"/api/projects/{pid}/views", json={"name": "v"}, headers=H).json()["id"]
    for s in range(6):
        _upload_image(pid, view, product(s)[0])
    client.post(f"/api/projects/{pid}/images/assign-splits", headers=H)
    ds = client.post(f"/api/projects/{pid}/datasets", headers=H, json={"approach": "normal_only"}).json()
    m = client.post(f"/api/projects/{pid}/models", headers=H, json={"dataset_version_id": ds["id"], "config": TINY}).json()
    r = client.post(f"/api/projects/{pid}/evaluations", headers=H, json={"model_ids": [m["id"]]})
    assert r.status_code == 409 and "validation incomplete" in r.json()["detail"]
    bad = client.post(f"/api/projects/{pid}/images", headers=H, data={"view_id": view},
                      files={"file": ("x.gif", b"GIF89a", "image/gif")})
    assert bad.status_code == 415


def test_gemini_sample_review_sends_three_images_and_is_only_a_signal():
    from app.services.vision.quality import gemini_review, review_passes
    from conftest import FakeGemini

    seen = {}

    def respond(prompt):
        seen["parts"] = prompt
        return {"matches_category": True, "in_intended_region": True, "plausible_for_material": False,
                "unintended_changes": False, "rationale": "thin dark line inside the region"}

    img, _ = product(9)
    r = gemini_review(FakeGemini({"sample_review": respond}), png(img), png(img), png(img[..., 0]), "crack",
                      "narrow fracture", "PA6")
    images = [p for p in seen["parts"] if getattr(p, "inline_data", None) is not None]
    assert len(images) == 3 and all(p.inline_data.mime_type == "image/png" for p in images)
    assert r.provenance.provider == "gemini" and review_passes(r) is True
    assert review_passes(None) is None  # not performed is not a pass


def test_gemini_image_adapter_composites_into_region_and_measures_leakage():
    from app.services.vision.generators import GeminiImageEditGenerator

    img, _ = product(4)
    edited = img.copy()
    edited[:, :] = (edited * 0.6).astype(np.uint8)  # the model changes the WHOLE image (worst case)

    class Part:
        def __init__(self, data):
            self.inline_data = type("D", (), {"mime_type": "image/png", "data": data})()

    class Resp:
        candidates = [type("C", (), {"content": type("K", (), {"parts": [Part(png(edited))]})()})()]
        usage_metadata = type("U", (), {"total_token_count": 1234})()

    class Models:
        def __init__(self):
            self.calls = []

        def generate_content(self, *, model, contents, config):
            self.calls.append((model, contents, config))
            return Resp()

    client_ = type("Client", (), {"models": Models()})()
    gen = GeminiImageEditGenerator(client_, "gemini-3.1-flash-image", max_retries=0)
    req = GenerationRequest("crack", polygon_mask(PART, img.shape[:2]), DefectVariation(size_min=0.15, size_max=0.2),
                            description="hairline crack")
    out = gen.generate(img, req, np.random.default_rng(1))
    model, contents, config = client_.models.calls[0]
    assert model == "gemini-3.1-flash-image" and "IMAGE" in config.response_modalities
    assert "from the left edge" in contents[0].text and len(contents) == 3  # prompt + photo + mask
    assert out.params["pre_composite_outside_change"] > 0.9  # leakage measured before compositing
    import cv2

    outside = diff_mask(img, out.image) & (1 - cv2.dilate(out.intended_mask, np.ones((25, 25), np.uint8)))
    assert outside.sum() == 0  # composited result only changes the requested region
    assert gen.provenance() .provider == "gemini" and out.params["usage_tokens"] == 1234


def test_gemini_image_adapter_waits_out_rate_limits():
    from app.services.vision.generators import GeminiImageEditGenerator

    img, _ = product(6)

    class RateLimited(Exception):
        code = 429

    class Part:
        def __init__(self, data):
            self.inline_data = type("D", (), {"mime_type": "image/png", "data": data})()

    class Resp:
        candidates = [type("C", (), {"content": type("K", (), {"parts": [Part(png(img))]})()})()]
        usage_metadata = None

    class Models:
        calls = 0

        def generate_content(self, **kw):
            Models.calls += 1
            if Models.calls <= 3:
                raise RateLimited("429 RESOURCE_EXHAUSTED")
            return Resp()

    gen = GeminiImageEditGenerator(type("C", (), {"models": Models()})(), "m", max_retries=1, rate_limit_wait_s=0)
    out = gen.generate(img, GenerationRequest("crack", polygon_mask(PART, img.shape[:2]), DefectVariation()),
                       np.random.default_rng(0))
    assert out.params["rate_limit_retries"] == 3 and Models.calls == 4  # 429s did not consume ordinary retries
