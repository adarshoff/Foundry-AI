"""Controlled experiment: normal-only vs random-synthetic vs FMEA-guided synthetic defects, evaluated on held-out
REAL defects of a benchmark project.

Everything runs through the platform services (same code as the API): registry load → document extraction and
audit → visual-inspectability approval → defect specs → generation batches → quality gate → dataset versions with
leakage checks → model training → evaluation on the real test set → per-failure-mode feedback.

Controls: identical backbone, head, epochs, threshold rule (quantile of validation-normal scores), base images and
number of synthetic samples for every synthetic strategy; several generation/training seeds.

Arms (data)
  A  normal_only                    PatchCore memory bank of normal training images
  B  random                         generic defect types at uniformly random image locations (no FMEA knowledge)
  B2 fmea_types_random_location     FMEA defect types/appearance, but random locations (ablation)
  C  fmea_guided                    FMEA defect types/appearance inside approved regions
Variants for the synthetic arms (model)
  head   patch classifier trained on normal + synthetic patches only
  fused  normal-model detector adapted with that classifier: z(PatchCore) + z(logit), standardised on validation
         normals (added after the first smoke run showed that head-only models do not generalise; both reported)

Usage:  python scripts/run_vision_benchmark.py [--seeds 0 1 2] [--per-image 1] [--benchmark mvtec_capsule]
Writes: data/evaluation/vision_results/<benchmark>_<timestamp>.json and .md (+ latest.json)
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
ROOT = BACKEND.parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--benchmark", default="mvtec_capsule")
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--per-image", type=int, default=1)
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--policy", default="structural_pass")
    args = ap.parse_args()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    work = ROOT / "data" / "evaluation" / "vision_runs" / f"{args.benchmark}_{stamp}"
    os.environ["FOUNDRY_DATA_DIR"] = str(work)
    os.environ["FOUNDRY_JOB_MODE"] = "inline"
    os.environ.setdefault("FOUNDRY_LLM_PROVIDER", "local")

    from app.config import get_settings
    from app.db import get_db
    from app.llm import get_llm, llm_status
    from app.schemas import (
        DefectSpec, EvaluationRun, FMEARecord, GenerationBatch, ImageAsset, ImageRegion, InspectionModel, Job,
        VisualAssessment, utcnow,
    )
    from app.services import samples
    from app.services.vision import workflow as vw
    from app.storage import get_storage

    settings = get_settings()
    settings.model_cache_dir.mkdir(parents=True, exist_ok=True)
    db, storage = get_db(), get_storage()
    try:
        llm = get_llm()
    except Exception:
        llm = None
    actor = "benchmark-runner"
    config_actor = "Benchmark configuration (Foundry developers)"
    t0 = time.perf_counter()
    log = lambda *a: print(f"[{time.perf_counter() - t0:7.1f}s]", *a, flush=True)  # noqa: E731

    project = samples.load_entry(db, storage, llm, "benchmark", args.benchmark, actor)
    jobs = [j for j in db.list(Job, project_id=project.id)]
    failed = [j for j in jobs if j.status == "failed"]
    if failed:
        raise SystemExit(f"Jobs failed: {[(j.type, j.error) for j in failed]}")
    images = db.list(ImageAsset, project_id=project.id)
    if not any(i.role == "real_defect" for i in images):
        raise SystemExit("No real defect images imported. Run scripts/fetch_benchmark_data.py first.")
    log("project", project.id, "images", len(images))

    # 1. Approve the visual assessments of the failure modes that the benchmark configuration maps to regions.
    regions = db.list(ImageRegion, project_id=project.id)
    region_of = {fid: r for r in regions for fid in r.fmea_record_ids}
    assessments = db.list(VisualAssessment, project_id=project.id)
    specs: list[DefectSpec] = []
    assessment_log = []
    for a in assessments:
        fm = db.get(FMEARecord, a.fmea_record_id)
        assessment_log.append({"fmea_key": a.fmea_key, "failure_mode": fm.failure_mode if fm else None,
                               "proposed": a.camera_inspectable, "category": a.defect_category,
                               "provider": a.provenance.provider})
        if a.fmea_record_id not in region_of:
            continue
        a.status, a.reviewed_by, a.reviewed_at = "approved", config_actor, utcnow()
        db.put(a)
        spec = vw.draft_spec(db, llm, a, region_of[a.fmea_record_id].id, material=None, actor=actor)
        specs.append(vw.approve_spec(db, spec, config_actor))
    log("specs", [(s.fmea_key, s.defect_category) for s in specs])

    train_normals = [i for i in images if i.role == "normal" and i.split == "train"]
    base_ids = [i.id for i in train_normals]
    generator = vw.get_generator("auto")
    arms = ["random", "fmea_types_random_location", "fmea_guided"]
    model_ids: list[str] = []
    gen_stats: dict[str, list] = {a: [] for a in arms}
    cfg = {"epochs": args.epochs}
    test_ds = vw.build_test_dataset(db, project.id, actor)
    all_results: dict = {}
    eval_ids: list[str] = []
    out = ROOT / "data" / "evaluation" / "vision_results"
    out.mkdir(parents=True, exist_ok=True)

    for seed in args.seeds:
        seed_models: list[str] = []
        ds = vw.build_training_dataset(db, storage, project.id, "normal_only", [], f"normal-only s{seed}", actor)
        m = InspectionModel(project_id=project.id, name=f"A normal-only (seed {seed})", approach="normal_only",
                            method="patchcore_resnet18", dataset_version_id=ds.id, config=cfg, seed=seed)
        db.put(m)
        vw.train_model(db, storage, m)
        model_ids.append(m.id)
        seed_models.append(m.id)
        a_model = m
        log("trained", m.name, "thr", round(m.threshold or 0, 4))
        for arm in arms:
            batch = GenerationBatch(project_id=project.id, strategy=arm,
                                    spec_ids=[] if arm == "random" else [s.id for s in specs],
                                    base_image_ids=base_ids, per_image=args.per_image, seed=1000 + seed,
                                    generator=generator.provenance(), created_by=actor)
            db.put(batch)
            counts = vw.run_generation(db, storage, llm, generator, batch, gemini_screen=llm is not None)
            policy = vw.apply_policy(db, batch, args.policy, actor)
            log("generated", arm, f"seed {seed}", counts, policy)
            gen_stats[arm].append({"seed": seed, **counts, **policy})
            ds = vw.build_training_dataset(db, storage, project.id, arm, [batch.id], f"{arm} s{seed}", actor)
            m = InspectionModel(project_id=project.id, name=f"{arm} (seed {seed})", approach=arm,
                                method="patch_classifier_resnet18", dataset_version_id=ds.id, config=cfg, seed=seed)
            db.put(m)
            vw.train_model(db, storage, m)
            model_ids.append(m.id)
            seed_models.append(m.id)
            log("trained", m.name, "synthetic approved", policy["approved"], "thr", round(m.threshold or 0, 4))
            fused = InspectionModel(project_id=project.id, name=f"{arm} fused (seed {seed})", approach=arm,
                                    method="fused_patchcore_classifier", dataset_version_id=ds.id, seed=seed,
                                    config=cfg | {"fusion_of": {"patchcore": a_model.id, "classifier": m.id}})
            db.put(fused)
            vw.train_model(db, storage, fused)
            model_ids.append(fused.id)
            seed_models.append(fused.id)
            log("trained", fused.name, "thr", round(fused.threshold or 0, 4))

        # Evaluate this seed immediately and checkpoint, so a crash loses at most one seed.
        seed_run = EvaluationRun(project_id=project.id, model_ids=seed_models, test_dataset_version_id=test_ds.id)
        db.put(seed_run)
        vw.evaluate(db, storage, seed_run)
        all_results.update(seed_run.results)
        eval_ids.append(seed_run.id)
        vw._model_cache.clear()
        (out / f"{args.benchmark}_{stamp}_partial.json").write_text(json.dumps(
            {"seeds_done": args.seeds[: args.seeds.index(seed) + 1], "per_model": {
                k: {kk: vv for kk, vv in v.items() if kk != "metrics"} | {
                    "metrics": {mk: mv for mk, mv in v["metrics"].items() if mk != "scores"}}
                for k, v in all_results.items()}}, indent=2), encoding="utf-8")
        log("evaluated seed", seed, len(seed_models), "models on", len(test_ds.items), "held-out images")

    class _Run:  # aggregate view over the per-seed evaluation runs
        results = all_results
        id = ",".join(eval_ids)

    run = _Run()

    # Aggregate per arm across seeds
    def agg(values):
        vals = [v for v in values if v is not None]
        if not vals:
            return None
        return {"mean": round(statistics.mean(vals), 4), "sd": round(statistics.stdev(vals), 4) if len(vals) > 1 else 0.0,
                "values": [round(v, 4) for v in vals]}

    fm_keys = {r.id: r.record_id for r in db.list(FMEARecord, project_id=project.id)}
    summary = {}

    def variant(r):
        if r["approach"] == "normal_only":
            return "normal_only"
        return f"{r['approach']}:{'fused' if r['method'] == 'fused_patchcore_classifier' else 'head'}"

    keys = ["normal_only"] + [f"{a}:{v}" for v in ("head", "fused") for a in arms]
    for key in keys:
        rs = [r for r in run.results.values() if variant(r) == key]
        if not rs:
            continue
        mets = [r["metrics"] for r in rs]
        cats = sorted({c for m in mets for c in m["per_category"]})
        summary[key] = {
            "n_models": len(rs),
            "image_auroc": agg([m["image_auroc"] for m in mets]),
            "pixel_auroc": agg([m["pixel_auroc"] for m in mets]),
            "recall": agg([m["recall"] for m in mets]),
            "precision": agg([m["precision"] for m in mets]),
            "false_reject_rate": agg([m["false_reject_rate"] for m in mets]),
            "false_negatives": agg([m["false_negatives"] for m in mets]),
            "latency_ms": agg([m["latency_ms_per_image"] for m in mets]),
            "per_category_recall": {c: agg([m["per_category"][c]["recall"] for m in mets]) for c in cats},
            "per_failure_mode_recall": {fm_keys.get(f, f): agg([m["per_failure_mode"][f]["recall"] for m in mets])
                                        for f in sorted({f for m in mets for f in m["per_failure_mode"]})},
        }
    n_def = sum(1 for i in test_ds.items if i.label == 1)
    n_norm = sum(1 for i in test_ds.items if i.label == 0)
    report = {
        "generated_at": stamp, "benchmark": args.benchmark, "project_id": project.id, "work_dir": str(work),
        "test_set": {"real_defects": n_def, "normals": n_norm, "dataset_version_id": test_ds.id,
                     "manifest_sha256": test_ds.manifest_sha256},
        "train": {"normal_train": len(train_normals),
                  "normal_val": sum(1 for i in images if i.role == "normal" and i.split == "val")},
        "seeds": args.seeds, "per_image": args.per_image, "approval_policy": args.policy,
        "generator": generator.provenance().model_dump(), "llm": llm_status(),
        "model_config": cfg, "threshold_rule": "0.95 quantile of validation-normal image scores (all arms)",
        "visual_assessments": assessment_log,
        "specs": [{"fmea_key": s.fmea_key, "category": s.defect_category, "region_id": s.region_id,
                   "provider": s.provenance.provider} for s in specs],
        "generation": gen_stats, "summary": summary, "evaluation_run_id": run.id,
        "per_model": {mid: {k: v for k, v in r.items() if k != "metrics"} | {
            "metrics": {k: v for k, v in r["metrics"].items() if k != "scores"}} for mid, r in run.results.items()},
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "runtime_s": round(time.perf_counter() - t0, 1)},
        "notes": [
            "All metrics measured on held-out REAL defect images never used for generation, training or thresholds.",
            "Synthetic samples were admitted by the documented policy shown above, not by individual human review.",
            f"Generator: {generator.provenance().provider} / {generator.provenance().model}.",
            "Image regions were drawn on normal training images only.",
        ],
    }
    (out / f"{args.benchmark}_{stamp}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "latest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / f"{args.benchmark}_{stamp}.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))


def fmt(a, pct=True):
    if a is None:
        return "n/a"
    m, sd = a["mean"], a["sd"]
    return f"{m * 100:.1f} ± {sd * 100:.1f}" if pct else f"{m:.1f} ± {sd:.1f}"


def markdown(r: dict) -> str:
    base = {"random": "B random synthetic", "fmea_types_random_location": "B2 FMEA types, random location",
            "fmea_guided": "C FMEA-guided synthetic"}
    names = {"normal_only": "A normal-only (PatchCore)"} | {
        f"{a}:{v}": f"{n} ({'adapted PatchCore' if v == 'fused' else 'head only'})"
        for a, n in base.items() for v in ("head", "fused")}
    lines = [f"# Vision benchmark: {r['benchmark']} ({r['generated_at']})", "",
             f"Held-out real test set: {r['test_set']['real_defects']} defects, {r['test_set']['normals']} normals. "
             f"Seeds: {r['seeds']}. Generator: {r['generator']['provider']} ({r['generator'].get('model')}). "
             f"Synthetic admission: {r['approval_policy']}. Threshold: {r['threshold_rule']}.", "",
             "| Approach | Image AUROC | Pixel AUROC | Recall @thr | Precision | False-reject rate | FN | ms/img |",
             "|---|---|---|---|---|---|---|---|"]
    for arm, s in r["summary"].items():
        lines.append(f"| {names[arm]} | {fmt(s['image_auroc'])} | {fmt(s['pixel_auroc'])} | {fmt(s['recall'])} | "
                     f"{fmt(s['precision'])} | {fmt(s['false_reject_rate'])} | {fmt(s['false_negatives'], False)} | "
                     f"{fmt(s['latency_ms'], False)} |")
    lines += ["", "Mean ± SD across seeds (percent).", "", "## Recall per failure mode (real defects)", ""]
    keys = sorted({k for s in r["summary"].values() for k in s["per_failure_mode_recall"]})
    lines.append("| Approach | " + " | ".join(keys) + " |")
    lines.append("|---|" + "---|" * len(keys))
    for arm, s in r["summary"].items():
        lines.append(f"| {names[arm]} | " + " | ".join(fmt(s["per_failure_mode_recall"].get(k)) for k in keys) + " |")
    lines += ["", "## Notes", ""] + [f"- {n}" for n in r["notes"]]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
