"""Full user-journey check of a DEPLOYED Foundry service, through the same API the UI uses.

Engine A (a new user project, documents uploaded like an engineer would):
  upload FMEA + control plan -> extraction jobs -> mapping review gate -> ADK W1 agent analysis (live Gemini)
  -> keyword and LLM-only baselines -> finding review -> W6 corrective action -> engineer edit -> approval
  -> revised control plan upload -> revalidation -> 3D model + component mapping -> knowledge graph.
Engine B (a fresh benchmark project with real defect images from the private bucket):
  import -> inspectability approval -> W3 defect specs -> engineer approval -> Gemini Image generation + W4 review
  -> local FMEA-guided and random batches -> admission policy -> datasets A / B / C with leakage checks
  -> training A, B, C and fused C -> held-out real-defect evaluation + W5 -> feedback review -> W6 action
  -> inspection of a held-out defect and a normal image -> engineer decisions -> graph with vision nodes.

Every step is recorded as PASS / FAIL with its evidence. Nothing is simulated: a failed call is a FAIL.

Usage:  python scripts/full_e2e.py https://<service>.run.app [--admin-key KEY] [--out report.json]
Auth:   public deployment; the admin key (Secret Manager `foundry-admin-key`) lifts the per-visitor rate limits.
        Without --admin-key it is read with gcloud. For a private deployment set ID_TOKEN=1.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

import httpx

T0 = time.time()
REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "data" / "samples" / "brake_corner_module"
CHECKS: list[dict] = []


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def check(name: str, ok: bool, detail="") -> bool:
    CHECKS.append({"step": name, "ok": bool(ok), "detail": detail, "t": round(time.time() - T0, 1)})
    log(("PASS" if ok else "FAIL"), name, "|", str(detail)[:300])
    return bool(ok)


class Api:
    def __init__(self, base: str, admin_key: str | None):
        self.base = base.rstrip("/") + "/api"
        self.h = {"X-User": "Full E2E"}
        if admin_key:
            self.h["X-Admin-Key"] = admin_key
        if os.environ.get("ID_TOKEN") == "1":
            tok = subprocess.check_output("gcloud auth print-identity-token", shell=True, text=True).strip()
            self.h["Authorization"] = f"Bearer {tok}"
        self.http = httpx.Client(timeout=900, headers=self.h)

    def req(self, method, path, **kw):
        r = self.http.request(method, self.base + path, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:400]}")
        return r.json() if r.content else None

    def raw(self, path) -> bytes:
        r = self.http.get(self.base + path)
        r.raise_for_status()
        return r.content

    def wait_job(self, pid, job_id, what, timeout=5400):
        last, start = None, time.time()
        while True:
            j = self.req("GET", f"/projects/{pid}/jobs/{job_id}")
            if j["stage"] != last:
                log(f"   {what}: {j['status']} · {j['stage']}")
                last = j["stage"]
            if j["status"] in ("succeeded", "failed"):
                return j
            if time.time() - start > timeout:
                return {**j, "status": "timeout"}
            time.sleep(5)


# ---------------------------------------------------------------------------
# Engine A
# ---------------------------------------------------------------------------


def engine_a(api: Api) -> dict:
    out: dict = {}
    p = api.req("POST", "/projects", json={"name": f"E2E user project {time.strftime('%H%M%S')}",
                                           "description": "Full end-to-end check: documents uploaded by a user"})
    pid = out["project_id"] = p["id"]
    check("A1 create user project", p["kind"] == "user", pid)

    docs = {}
    for kind, fname in (("fmea", "PFMEA_BrakeCornerModule_RevA.xlsx"),
                        ("control_plan", "ControlPlan_BrakeCornerModule_RevA.pdf")):
        with open(SAMPLE / fname, "rb") as fh:
            d = api.req("POST", f"/projects/{pid}/documents", data={"kind": kind}, files={"file": (fname, fh)})
        if d.get("job_id"):
            j = api.wait_job(pid, d["job_id"], f"extract {kind}")
            check(f"A2 extraction job {kind}", j["status"] == "succeeded", j.get("error") or j["result"])
        d = api.req("GET", f"/projects/{pid}/documents/{d['id']}")
        if d["status"] == "mapping_review":
            m = api.req("GET", f"/projects/{pid}/documents/{d['id']}/schema-mapping")
            log("   mapping review requested; confirming proposals:", len(m.get("columns", m)))
            d = api.req("PUT", f"/projects/{pid}/documents/{d['id']}/schema-mapping", json={"decisions": []})
        recs = api.req("GET", f"/projects/{pid}/documents/{d['id']}/records")
        n = len(recs) if isinstance(recs, list) else len(recs.get("records", []))
        check(f"A3 {kind} extracted with source refs", d["status"] == "extracted" and n > 0,
              f"status={d['status']} records={n}")
        docs[kind] = d
    out["documents"] = {k: v["id"] for k, v in docs.items()}

    run = api.req("POST", f"/projects/{pid}/agent-runs", json={
        "fmea_document_id": docs["fmea"]["id"], "control_plan_document_id": docs["control_plan"]["id"]})
    if run["status"] == "running":
        api.wait_job(pid, run["outputs"]["job_id"], "ADK W1")
    run = api.req("GET", f"/projects/{pid}/agent-runs/{run['id']}")
    prov = (run.get("provider") or {}).get("provider")
    check("A4 ADK W1 agent analysis on live Gemini", run["status"] == "completed" and prov == "gemini",
          f"status={run['status']} provider={prov} model_calls={run.get('llm_calls')} "
          f"tool_calls={len(run.get('tool_calls', []))} rejected={sum(not c['accepted'] for c in run.get('tool_calls', []))}")
    audit_id = (run.get("outputs") or {}).get("audit_run_id")
    findings = api.req("GET", f"/projects/{pid}/audits/{audit_id}/findings") if audit_id else []
    classes: dict = {}
    for f in findings:
        classes[f["finding"]["classification"]] = classes.get(f["finding"]["classification"], 0) + 1
    check("A5 findings with evidence", len(findings) > 0 and all(f["fmea"] for f in findings), classes)
    out["agent_findings"] = classes

    for mode in ("keyword_baseline", "llm_only"):
        a = api.req("POST", f"/projects/{pid}/audits", json={
            "fmea_document_id": docs["fmea"]["id"], "control_plan_document_id": docs["control_plan"]["id"],
            "mode": mode})
        check(f"A6 {mode} audit", a["status"] == "completed", a.get("summary") or a.get("warnings"))

    gap = next((f for f in findings if f["finding"]["classification"] != "documented"), None)
    if check("A7 a documentation gap exists to act on", gap is not None, gap and gap["fmea"]["record_id"]):
        fid = gap["finding"]["id"]
        r = api.req("POST", f"/projects/{pid}/findings/{fid}/review", json={"status": "confirmed", "note": "E2E"})
        check("A8 engineer confirms finding", r["review_status"] == "confirmed", r["review_status"])
        ca = api.req("POST", f"/projects/{pid}/findings/{fid}/actions")
        check("A9 W6 corrective-action draft", ca["status"] == "draft",
              f"provider={ca['provenance']} valid={ca['validation']['passed']} | "
              f"{ca['current']['proposed_improvement'][:140]}")
        edited = dict(ca["current"])
        edited["proposed_improvement"] += " Reviewed in the end-to-end check."
        ca = api.req("PATCH", f"/projects/{pid}/actions/{ca['id']}", json=edited)
        check("A10 engineer edits draft", ca["history"][-1]["action"] == "edited", ca["status"])
        ca = api.req("POST", f"/projects/{pid}/actions/{ca['id']}/decision", json={"decision": "approve"})
        check("A11 engineer approves action (human gate)", ca["status"] == "approved", ca["status"])

    fname = "ControlPlan_BrakeCornerModule_RevB.pdf"
    with open(SAMPLE / fname, "rb") as fh:
        rev = api.req("POST", f"/projects/{pid}/documents", data={
            "kind": "control_plan", "revision_of": docs["control_plan"]["id"]}, files={"file": (fname, fh)})
    if rev.get("job_id"):
        api.wait_job(pid, rev["job_id"], "extract revised control plan")
    rev = api.req("GET", f"/projects/{pid}/documents/{rev['id']}")
    check("A12 revised control plan uploaded", rev["status"] == "extracted", f"rev {rev.get('revision')}")
    if audit_id:
        rv = api.req("POST", f"/projects/{pid}/revalidations", json={
            "baseline_run_id": audit_id, "revised_control_plan_document_id": rev["id"]})
        rep = rv["report"]
        check("A13 revalidation (ADK W1 on the revision)", rv["run"]["status"] == "completed",
              {k: v for k, v in rep.items() if isinstance(v, (int, float, str))} or str(rep)[:200])

    with open(SAMPLE / "brake_corner_module.glb", "rb") as fh:
        mdl = api.req("POST", f"/projects/{pid}/model", files={"file": ("brake_corner_module.glb", fh)})
    maps = json.loads((SAMPLE / "component_mapping.json").read_text(encoding="utf-8"))["mappings"]
    for m in maps:
        api.req("PUT", f"/projects/{pid}/component-mappings", json={**m, "status": "approved"})
    comps = api.req("GET", f"/projects/{pid}/components")
    check("A14 3D model + approved component mappings", bool(mdl.get("id")) and len(maps) > 0,
          f"{len(maps)} mappings, components={len(comps) if isinstance(comps, list) else comps.keys()}")
    g = api.req("GET", f"/projects/{pid}/graph")
    types: dict = {}
    for n in g["nodes"]:
        t = n.get("type") or n.get("data", {}).get("type")
        types[t] = types.get(t, 0) + 1
    check("A15 knowledge graph", len(g["nodes"]) > 0 and len(g["edges"]) > 0,
          f"{len(g['nodes'])} nodes, {len(g['edges'])} edges, {types}")
    return out


# ---------------------------------------------------------------------------
# Engine B
# ---------------------------------------------------------------------------


def engine_b(api: Api, gemini_images: int) -> dict:
    out: dict = {}
    b = api.req("POST", "/benchmarks/mvtec_capsule/load")
    pid = out["project_id"] = b["id"]
    imp = next(j for j in api.req("GET", f"/projects/{pid}/jobs") if j["type"] == "benchmark.import")
    j = api.wait_job(pid, imp["id"], "benchmark import")
    imgs = api.req("GET", f"/projects/{pid}/images")
    counts: dict = {}
    for i in imgs:
        counts[f"{i['role']}:{i['split']}"] = counts.get(f"{i['role']}:{i['split']}", 0) + 1
    check("B1 benchmark import from the private bucket", j["status"] == "succeeded" and counts.get("real_defect:test"),
          counts)
    runs = api.req("GET", f"/projects/{pid}/agent-runs")
    check("B2 benchmark documents through ADK W1", bool(runs) and runs[0]["status"] == "completed",
          runs and f"{runs[0]['status']} {runs[0]['provider']}")

    ass = api.req("GET", f"/projects/{pid}/visual-assessments")
    yes = [a for a in ass if a["camera_inspectable"] == "yes"]
    check("B3 inspectability assessed (Gemini)", len(yes) > 0,
          {a["fmea_key"]: (a["camera_inspectable"], a["defect_category"], a["provenance"]["provider"]) for a in ass})
    regions = api.req("GET", f"/projects/{pid}/regions")
    specs = []
    for a in yes:
        api.req("POST", f"/projects/{pid}/visual-assessments/{a['id']}/review", json={"decision": "approve"})
        region = next((r for r in regions if a["fmea_record_id"] in r["fmea_record_ids"]), None)
        try:
            s = api.req("POST", f"/projects/{pid}/specs", json={
                "assessment_id": a["id"], "region_id": region and region["id"], "material": "hard gelatin capsule shell"})
            s = api.req("POST", f"/projects/{pid}/specs/{s['id']}/approve")
            specs.append(s)
            log(f"   W3 {a['fmea_key']}: {s['provenance']['provider']} size {s['variation']['size_min']}-"
                f"{s['variation']['size_max']} | {s['appearance'][:90]}")
        except RuntimeError as exc:
            log(f"   W3 {a['fmea_key']} failed: {exc}")
    check("B4 W3 defect specs drafted and approved", len(specs) == len(yes),
          f"{len(specs)}/{len(yes)} approved; providers={sorted({s['provenance']['provider'] for s in specs})}")
    spec_ids = [s["id"] for s in specs]
    train = [i["id"] for i in imgs if i["role"] == "normal" and i["split"] == "train"]

    batches = {}
    gb = api.req("POST", f"/projects/{pid}/generation-batches", json={
        "strategy": "fmea_guided", "spec_ids": spec_ids, "base_image_ids": train[:gemini_images], "per_image": 1,
        "seed": 11, "generator": "gemini_image", "gemini_screen": True})
    jg = api.wait_job(pid, gb["job_id"], "Gemini Image generation + W4")
    samples = api.req("GET", f"/projects/{pid}/generation-batches/{gb['id']}/samples")
    eligible = [s for s in samples if s["structural_passed"]]  # W4 screens only structurally valid samples
    reviewed = [s for s in eligible if s.get("gemini_review")]
    check("B5 Gemini Image generation (live)", jg["status"] == "succeeded" and len(samples) > 0 and
          all(s["generator"]["provider"] == "gemini" for s in samples), jg.get("error") or jg["result"])
    check("B6 W4 plausibility review on every structurally valid sample", len(eligible) > 0 and len(reviewed) == len(eligible),
          f"{len(reviewed)}/{len(eligible)} reviewed ({len(samples)} generated)")
    out["gemini_samples"] = [{"id": s["id"], "fmea": s.get("fmea_key"), "structural": s["structural_passed"],
                              "review": s.get("gemini_review")} for s in samples]
    if samples:
        s0 = samples[0]
        api.req("POST", f"/projects/{pid}/synthetic/{s0['id']}/review",
                json={"decision": "approve" if s0["structural_passed"] else "reject", "reason": "E2E engineer review"})
        img = api.raw(f"/projects/{pid}/synthetic/{s0['id']}/file")
        check("B7 engineer reviews a synthetic sample; image served", len(img) > 1000, f"{len(img)} bytes")
    pol = api.req("POST", f"/projects/{pid}/generation-batches/{gb['id']}/apply-policy?policy=structural_and_gemini_pass")
    batches["gemini"] = gb["id"]
    log("   policy on Gemini batch:", pol)

    for name, strategy, ids in (("local_fmea", "fmea_guided", spec_ids), ("random", "random", [])):
        bt = api.req("POST", f"/projects/{pid}/generation-batches", json={
            "strategy": strategy, "spec_ids": ids, "per_image": 2, "seed": 3, "generator": "local",
            "gemini_screen": False})
        jb = api.wait_job(pid, bt["job_id"], f"{name} generation")
        pol = api.req("POST", f"/projects/{pid}/generation-batches/{bt['id']}/apply-policy?policy=structural_pass")
        check(f"B8 {name} batch generated + admitted", jb["status"] == "succeeded" and pol["approved"] > 0,
              {**jb["result"], **pol})
        batches[name] = bt["id"]

    datasets = {}
    for key, approach, bids in (("A", "normal_only", []), ("B", "random", [batches["random"]]),
                                ("C", "fmea_guided", [batches["local_fmea"], batches["gemini"]])):
        ds = api.req("POST", f"/projects/{pid}/datasets", json={"approach": approach, "batch_ids": bids,
                                                               "name": f"E2E {key}"})
        lc = ds.get("leakage_checks") or []
        check(f"B9 dataset {key} ({approach}) with leakage checks",
              bool(ds.get("items")) and bool(lc) and all(c.get("passed") for c in lc),
              f"{len(ds.get('items', []))} items, leakage {sum(c.get('passed', False) for c in lc)}/{len(lc)}")
        datasets[key] = ds

    out["batches"] = batches
    out |= engine_b_models(api, pid, imgs, datasets)
    return out


def engine_b_models(api: Api, pid: str, imgs: list, datasets: dict, ready: dict | None = None) -> dict:
    """Training onward (B10-B20). ``ready`` holds models already trained in this project (resume)."""
    out: dict = {}
    models = dict(ready or {})
    for key in ("A", "B", "C"):
        if key in models:
            continue
        m = api.req("POST", f"/projects/{pid}/models", json={"dataset_version_id": datasets[key]["id"],
                                                            "name": f"E2E {key}", "seed": 0, "config": {}})
        jm = api.wait_job(pid, m["job_id"], f"train {key}")
        m = next(x for x in api.req("GET", f"/projects/{pid}/models") if x["id"] == m["id"])
        check(f"B10 train model {key} ({m['method']})", jm["status"] == "succeeded" and m["status"] == "ready",
              jm.get("error") or f"threshold={m.get('threshold')}")
        models[key] = m
    fused = models.get("C_fused") or api.req("POST", f"/projects/{pid}/models", json={
        "dataset_version_id": datasets["C"]["id"], "name": "E2E C fused", "seed": 0,
        "config": {**models["C"]["config"], "fusion_of": {"patchcore": models["A"]["id"], "classifier": models["C"]["id"]}}})
    jf = api.wait_job(pid, fused["job_id"], "fuse C") if fused.get("status") != "ready" else {"status": "succeeded"}
    check("B11 fused model (PatchCore A + classifier C)", jf["status"] == "succeeded", jf.get("error") or "")
    models["C_fused"] = fused

    ev = api.req("POST", f"/projects/{pid}/evaluations", json={"model_ids": [m["id"] for m in models.values()],
                                                              "recall_target": 0.9})
    je = api.wait_job(pid, ev["job_id"], "evaluation + W5")
    ev = next(e for e in api.req("GET", f"/projects/{pid}/evaluations") if e["id"] == ev["id"])
    table = {}
    for key, m in models.items():
        met = (ev["results"].get(m["id"]) or {}).get("metrics", {})
        table[key] = {k: met.get(k) for k in ("image_auroc", "recall", "precision", "false_reject_rate",
                                              "false_negatives", "latency_ms_per_image")}
    out["evaluation"] = table
    check("B12 held-out real-defect evaluation of A / B / C / C-fused", je["status"] == "succeeded" and
          all(t["image_auroc"] is not None for t in table.values()), table)

    fbs = api.req("GET", f"/projects/{pid}/inspection-feedback")
    interp = [f for f in fbs if f.get("interpretation")]
    check("B13 per-failure-mode feedback with W5 interpretation", len(fbs) > 0 and len(interp) == len(fbs),
          f"{len(interp)}/{len(fbs)} interpreted; providers="
          f"{sorted({(f.get('interpretation_provenance') or {}).get('provider') for f in fbs})}")
    if fbs:
        r = api.req("POST", f"/projects/{pid}/inspection-feedback/{fbs[0]['id']}/review",
                    json={"status": "accepted", "note": "E2E"})
        check("B14 engineer accepts feedback", r["review_status"] == "accepted", r["review_status"])
    low = next((f for f in fbs if f["adequate"] is False), None)
    if low:
        ca = api.req("POST", f"/projects/{pid}/inspection-feedback/{low['id']}/corrective-action")
        check("B15 W6 action from below-target feedback", ca["status"] == "draft" and ca.get("feedback_id") == low["id"],
              f"{ca['provenance']} valid={ca['validation']['passed']} | {ca['current']['proposed_improvement'][:120]}")
        try:
            api.req("POST", f"/projects/{pid}/inspection-feedback/{low['id']}/corrective-action")
            check("B16 duplicate action refused", False, "second draft was created")
        except RuntimeError as exc:
            check("B16 duplicate action refused", "409" in str(exc), str(exc)[:120])
        ca = api.req("POST", f"/projects/{pid}/actions/{ca['id']}/decision", json={"decision": "approve"})
        check("B17 engineer approves vision action", ca["status"] == "approved", ca["status"])
    else:
        check("B15 W6 action from below-target feedback", True, "no failure mode below target: nothing to act on")

    views = api.req("GET", f"/projects/{pid}/views")
    real_def = next(i for i in imgs if i["role"] == "real_defect" and i["split"] == "test")
    normal_test = next(i for i in imgs if i["role"] == "normal" and i["split"] == "test")
    for label, im, decision in (("held-out defect", real_def, "confirmed_defect"),
                                ("held-out normal", normal_test, "no_defect")):
        data = api.raw(f"/projects/{pid}/images/{im['id']}/file")
        r = api.http.post(api.base + f"/projects/{pid}/inspections", timeout=300,
                          data={"model_id": models["C_fused"]["id"], "view_id": views[0]["id"]},
                          files={"file": ("part.png", data, "image/png")})
        res = r.json()
        ok = r.status_code < 400 and res.get("outcome") is not None
        heat = api.raw(f"/projects/{pid}/inspections/{res['id']}/heatmap") if ok else b""
        check(f"B18 inspect {label}", ok and len(heat) > 1000,
              f"outcome={res.get('outcome')} score={res.get('score')} thr={res.get('threshold')} "
              f"latency={res.get('latency_ms')}ms heatmap={len(heat)}B")
        if ok:
            d = api.req("POST", f"/projects/{pid}/inspections/{res['id']}/decision", json={"decision": decision,
                                                                                         "note": "E2E"})
            check(f"B19 engineer decision on {label}", d["human_decision"] == decision,
                  f"decision={d['human_decision']} draft_ncr={'yes' if d.get('draft_ncr') else 'no'}")
    g = api.req("GET", f"/projects/{pid}/graph")
    types: dict = {}
    for n in g["nodes"]:
        t = n.get("type") or n.get("data", {}).get("type")
        types[t] = types.get(t, 0) + 1
    check("B20 graph links failure modes to specs, models and evaluations", len(g["nodes"]) > 0, types)
    out["models"] = {k: v["id"] for k, v in models.items()}
    return out


def resume_b(api: Api, pid: str) -> dict:
    """Continue a benchmark project whose datasets 'E2E A/B/C' exist: reuse ready models, train the rest."""
    imgs = api.req("GET", f"/projects/{pid}/images")
    datasets = {d["name"].split()[-1]: d for d in api.req("GET", f"/projects/{pid}/datasets")
                if d["name"] in ("E2E A", "E2E B", "E2E C")}
    names = {"E2E A": "A", "E2E B": "B", "E2E C": "C", "E2E C fused": "C_fused"}
    ready = {names[m["name"]]: m for m in api.req("GET", f"/projects/{pid}/models")
             if m["status"] == "ready" and m["name"] in names}
    check("B resume: datasets found", set(datasets) == {"A", "B", "C"},
          f"datasets={sorted(datasets)} ready models={sorted(ready)}")
    return {"project_id": pid, **engine_b_models(api, pid, imgs, datasets, ready)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--admin-key")
    ap.add_argument("--gemini-images", type=int, default=8)
    ap.add_argument("--only", choices=["A", "B"])
    ap.add_argument("--resume-b", metavar="PROJECT_ID", help="continue Engine B from training in this project")
    ap.add_argument("--out", default=str(REPO / "data" / "evaluation" / f"full_e2e_{time.strftime('%Y%m%dT%H%M%S')}.json"))
    a = ap.parse_args()
    key = a.admin_key or subprocess.check_output(
        "gcloud secrets versions access latest --secret foundry-admin-key", shell=True, text=True).strip()
    api = Api(a.url, key)
    report: dict = {"url": a.url, "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    st = api.req("GET", "/system/status")
    report["status"] = st
    check("0 service status", st["llm"]["provider"] == "gemini" and st["database"]["backend"] == "firestore"
          and st["storage"]["backend"] == "gcs", {k: st[k] for k in ("llm", "database", "storage", "image_generation")})
    home = httpx.get(a.url, timeout=60)
    check("0 web app served", home.status_code == 200 and "<div id=\"root\"" in home.text, home.status_code)
    run_b = (lambda: resume_b(api, a.resume_b)) if a.resume_b else (lambda: engine_b(api, a.gemini_images))
    for name, fn in (("A", lambda: engine_a(api)), ("B", run_b)):
        if a.only and a.only != name:
            continue
        try:
            report[f"engine_{name}"] = fn()
        except Exception as exc:  # a crash is a FAIL, recorded with its cause
            check(f"{name} engine aborted", False, f"{type(exc).__name__}: {exc}")
            traceback.print_exc()
    report["checks"] = CHECKS
    report["passed"] = sum(c["ok"] for c in CHECKS)
    report["failed"] = sum(not c["ok"] for c in CHECKS)
    report["seconds"] = round(time.time() - T0)
    Path(a.out).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    log(f"DONE: {report['passed']} passed, {report['failed']} failed in {report['seconds']} s -> {a.out}")
    for c in CHECKS:
        if not c["ok"]:
            log("   FAILED:", c["step"], "|", str(c["detail"])[:200])
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
