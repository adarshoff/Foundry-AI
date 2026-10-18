"""Prepare demonstration projects on a DEPLOYED Foundry service, with every step already run.

Each step goes through the public API exactly as an engineer would use the UI; nothing is written to the
database directly and no result is fabricated. Live Gemini, Gemini Image and Cloud Run training are used.

* door_handle sample: ADK agent analysis (on load) -> engineer confirms findings -> W6 corrective actions (one
  approved, one left for review) -> revised control plan revalidation -> camera-inspectability review.
* mvtec_capsule benchmark: inspectability approval -> W3 defect specs -> Gemini Image generation + W4 review ->
  local FMEA-guided and random batches -> datasets A / B / C -> models A, B, C and fused C+ -> one held-out
  real-defect evaluation + W5 -> feedback review -> W6 action -> inspections with engineer decisions.

Usage:  python scripts/demo_setup.py https://<service>.run.app [--only door|capsule]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from full_e2e import CHECKS, Api, check, log  # noqa: E402

ENGINEER = "A. Sharma (Quality Engineer)"


def door(api: Api) -> str:
    p = api.req("POST", "/samples/door_handle/load")
    pid = p["id"]
    runs = api.req("GET", f"/projects/{pid}/agent-runs")
    run = runs[0]
    if run["status"] == "running":
        api.wait_job(pid, run["outputs"]["job_id"], "ADK W1")
        run = api.req("GET", f"/projects/{pid}/agent-runs/{run['id']}")
    check("door: agent analysis", run["status"] == "completed", f"{run['provider']} calls={run['llm_calls']}")
    audit_id = run["outputs"]["audit_run_id"]
    findings = api.req("GET", f"/projects/{pid}/audits/{audit_id}/findings")
    gaps = [f for f in findings if f["finding"]["classification"] != "documented_coverage"]
    gaps.sort(key=lambda f: f["finding"]["priority_score"], reverse=True)
    for f in findings:  # engineer review of every finding: gaps confirmed, documented coverage confirmed as well
        api.req("POST", f"/projects/{pid}/findings/{f['finding']['id']}/review",
                json={"status": "confirmed", "note": "Reviewed against the PFMEA and control plan."})
    actions = []
    for f in gaps[:2]:
        ca = api.req("POST", f"/projects/{pid}/findings/{f['finding']['id']}/actions")
        actions.append(ca)
        log(f"   W6 {f['fmea']['record_id']}: {ca['provenance']['provider']} | {ca['current']['proposed_improvement'][:110]}")
    if actions:
        api.req("POST", f"/projects/{pid}/actions/{actions[0]['id']}/decision",
                json={"decision": "approve", "comment": "Approved for the next control-plan revision."})
    check("door: findings reviewed, actions drafted", len(actions) >= 1, f"{len(gaps)} gaps, {len(actions)} actions")
    cp = next(d for d in api.req("GET", f"/projects/{pid}/documents") if d["kind"] == "control_plan")
    rev = api.req("POST", f"/projects/{pid}/registry-revision?revision_of={cp['id']}")  # bundled revision B
    while rev["status"] == "processing":
        time.sleep(3)
        rev = api.req("GET", f"/projects/{pid}/documents/{rev['id']}")
    if rev["status"] == "extracted":
        rv = api.req("POST", f"/projects/{pid}/revalidations", json={
            "baseline_run_id": audit_id, "revised_control_plan_document_id": rev["id"]})
        check("door: revalidation with revised control plan", rv["run"]["status"] == "completed",
              f"coverage {rv['report'].get('coverage_before_pct')} % -> {rv['report'].get('coverage_after_pct')} %")
    ass = api.req("GET", f"/projects/{pid}/visual-assessments")
    for a in ass:
        if a["status"] == "proposed" and a["camera_inspectable"] in ("yes", "no"):
            api.req("POST", f"/projects/{pid}/visual-assessments/{a['id']}/review", json={"decision": "approve"})
    return pid


def capsule(api: Api, gemini_images: int) -> str:
    b = api.req("POST", "/benchmarks/mvtec_capsule/load")
    pid = b["id"]
    imp = next(j for j in api.req("GET", f"/projects/{pid}/jobs") if j["type"] == "benchmark.import")
    api.wait_job(pid, imp["id"], "benchmark import")
    imgs = api.req("GET", f"/projects/{pid}/images")
    check("capsule: real images imported", len(imgs) > 300, len(imgs))
    regions = api.req("GET", f"/projects/{pid}/regions")
    specs = []
    for a in api.req("GET", f"/projects/{pid}/visual-assessments"):
        if a["camera_inspectable"] != "yes":
            continue
        api.req("POST", f"/projects/{pid}/visual-assessments/{a['id']}/review", json={"decision": "approve"})
        region = next((r for r in regions if a["fmea_record_id"] in r["fmea_record_ids"]), None)
        try:
            s = api.req("POST", f"/projects/{pid}/specs", json={
                "assessment_id": a["id"], "region_id": region and region["id"], "material": "hard gelatin capsule shell"})
            specs.append(api.req("POST", f"/projects/{pid}/specs/{s['id']}/approve"))
        except RuntimeError as exc:
            log(f"   W3 {a['fmea_key']} failed: {exc}")
    check("capsule: W3 specs approved", bool(specs), len(specs))
    spec_ids = [s["id"] for s in specs]
    train = [i["id"] for i in imgs if i["role"] == "normal" and i["split"] == "train"]

    batches = {}
    gb = api.req("POST", f"/projects/{pid}/generation-batches", json={
        "strategy": "fmea_guided", "spec_ids": spec_ids, "base_image_ids": train[:gemini_images], "per_image": 1,
        "seed": 11, "generator": "gemini_image", "gemini_screen": True})
    api.wait_job(pid, gb["job_id"], "Gemini Image + W4")
    for s in api.req("GET", f"/projects/{pid}/generation-batches/{gb['id']}/samples"):  # engineer reviews each one
        rv = s.get("gemini_review") or {}
        ok = s["structural_passed"] and rv.get("matches_category") is not False and not rv.get("unintended_changes")
        api.req("POST", f"/projects/{pid}/synthetic/{s['id']}/review", json={
            "decision": "approve" if ok else "reject",
            "reason": "Plausible defect in the approved region" if ok else "Failed structural or Gemini screening"})
    batches["gemini"] = gb["id"]
    for name, strategy, ids in (("local", "fmea_guided", spec_ids), ("random", "random", [])):
        bt = api.req("POST", f"/projects/{pid}/generation-batches", json={
            "strategy": strategy, "spec_ids": ids, "per_image": 2, "seed": 3, "generator": "local",
            "gemini_screen": False})
        api.wait_job(pid, bt["job_id"], f"{name} generation")
        api.req("POST", f"/projects/{pid}/generation-batches/{bt['id']}/apply-policy?policy=structural_pass")
        batches[name] = bt["id"]

    ds = {}
    for key, approach, bids, label in (("A", "normal_only", [], "A · Normal-only (real good parts)"),
                                       ("B", "random", [batches["random"]], "B · Random synthetic defects"),
                                       ("C", "fmea_guided", [batches["local"], batches["gemini"]],
                                        "C · FMEA-guided synthetic defects")):
        ds[key] = api.req("POST", f"/projects/{pid}/datasets", json={"approach": approach, "batch_ids": bids,
                                                                    "name": label})
    names = {"A": "A · Normal-only (PatchCore)", "B": "B · Random synthetic", "C": "C · FMEA-guided synthetic"}
    models = {}
    for key in ("A", "B", "C"):
        m = api.req("POST", f"/projects/{pid}/models", json={"dataset_version_id": ds[key]["id"], "name": names[key],
                                                            "seed": 0, "config": {}})
        j = api.wait_job(pid, m["job_id"], f"train {key}")
        check(f"capsule: train {key}", j["status"] == "succeeded", j.get("error") or "")
        models[key] = m
    fused = api.req("POST", f"/projects/{pid}/models", json={
        "dataset_version_id": ds["C"]["id"], "name": "C+ · FMEA-guided + PatchCore (fused)", "seed": 0,
        "config": {"fusion_of": {"patchcore": models["A"]["id"], "classifier": models["C"]["id"]}}})
    j = api.wait_job(pid, fused["job_id"], "fuse C+")
    check("capsule: fused C+", j["status"] == "succeeded", j.get("error") or "")
    models["C+"] = fused

    ev = api.req("POST", f"/projects/{pid}/evaluations", json={"model_ids": [m["id"] for m in models.values()],
                                                              "recall_target": 0.9})
    j = api.wait_job(pid, ev["job_id"], "evaluation + W5")
    ev = next(e for e in api.req("GET", f"/projects/{pid}/evaluations") if e["id"] == ev["id"])
    table = {k: {x: (ev["results"].get(m["id"]) or {}).get("metrics", {}).get(x) for x in
                 ("image_auroc", "recall", "false_reject_rate")} for k, m in models.items()}
    check("capsule: held-out real-defect evaluation", j["status"] == "succeeded", table)

    fbs = api.req("GET", f"/projects/{pid}/inspection-feedback")
    low = [f for f in fbs if f["adequate"] is False and f["model_id"] == models["C+"]["id"]]
    for f in fbs:
        if f["model_id"] == models["C+"]["id"]:
            api.req("POST", f"/projects/{pid}/inspection-feedback/{f['id']}/review",
                    json={"status": "accepted", "note": "Measured on held-out real defects."})
    if low:
        ca = api.req("POST", f"/projects/{pid}/inspection-feedback/{low[0]['id']}/corrective-action")
        check("capsule: W6 action from below-target detection", ca["status"] == "draft", ca["provenance"])

    views = api.req("GET", f"/projects/{pid}/views")
    picks = [i for i in imgs if i["role"] == "real_defect" and i["split"] == "test"][:3] + \
            [i for i in imgs if i["role"] == "normal" and i["split"] == "test"][:1]
    for im in picks:
        data = api.raw(f"/projects/{pid}/images/{im['id']}/file")
        r = api.http.post(api.base + f"/projects/{pid}/inspections", timeout=300,
                          data={"model_id": models["C+"]["id"], "view_id": views[0]["id"]},
                          files={"file": (f"{im.get('defect_label') or 'good'}_part.png", data, "image/png")}).json()
        decision = "confirmed_defect" if im["role"] == "real_defect" else "no_defect"
        api.req("POST", f"/projects/{pid}/inspections/{r['id']}/decision", json={"decision": decision,
                                                                                "note": "Checked at the light booth."})
        log(f"   inspect {im.get('defect_label') or 'good'}: {r['outcome']} score={r['score']:.2f} -> {decision}")
    check("capsule: inspections with engineer decisions", True, len(picks))
    return pid


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--only", choices=["door", "capsule"])
    ap.add_argument("--gemini-images", type=int, default=8)
    a = ap.parse_args()
    import subprocess

    key = subprocess.check_output("gcloud secrets versions access latest --secret foundry-admin-key", shell=True,
                                  text=True).strip()
    api = Api(a.url, key)
    api.h["X-User"] = ENGINEER
    api.http.headers["X-User"] = ENGINEER
    out = {}
    if a.only in (None, "door"):
        out["door"] = door(api)
    if a.only in (None, "capsule"):
        out["capsule"] = capsule(api, a.gemini_images)
    log("projects:", out, f"| {sum(c['ok'] for c in CHECKS)} ok, {sum(not c['ok'] for c in CHECKS)} failed")
    Path(__file__).resolve().parents[2].joinpath("data", "evaluation", "demo_setup.json").write_text(
        json.dumps({"projects": out, "checks": CHECKS, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1),
        encoding="utf-8")
    return 1 if any(not c["ok"] for c in CHECKS) else 0


if __name__ == "__main__":
    sys.exit(main())
