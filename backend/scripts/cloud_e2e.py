"""End-to-end check of a DEPLOYED Foundry service (Cloud Run + Firestore + Cloud Storage + live Gemini).

Drives the public API exactly like the UI: sample load (ADK W1), benchmark load (images from the bucket),
defect spec (W3), Gemini Image generation + plausibility review (W4), training, real-defect evaluation +
interpretation (W5), corrective action from feedback (W6). Prints a timed log; spends a small amount of credits.

Usage:  python scripts/cloud_e2e.py https://<service>.run.app [--images 4]
Auth:   uses `gcloud auth print-identity-token` (the caller needs roles/run.invoker).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

import httpx

T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/") + "/api"
        self._token, self._exp = None, 0.0

    def _headers(self):
        if time.time() > self._exp:
            self._token = subprocess.check_output("gcloud auth print-identity-token", shell=True, text=True).strip()
            self._exp = time.time() + 45 * 60
        return {"Authorization": f"Bearer {self._token}", "X-User": "Cloud E2E"}

    def req(self, method, path, **kw):
        r = httpx.request(method, self.base + path, headers=self._headers(), timeout=900, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None

    def wait_job(self, pid, job_id, what, timeout=3600):
        last = None
        while True:
            j = self.req("GET", f"/projects/{pid}/jobs/{job_id}")
            if j["stage"] != last:
                log(f"   {what}: {j['status']} · {j['stage']}")
                last = j["stage"]
            if j["status"] in ("succeeded", "failed"):
                if j["status"] == "failed":
                    raise SystemExit(f"{what} failed: {j['error']}")
                return j
            if time.time() - T0 > timeout:
                raise SystemExit(f"{what} timed out")
            time.sleep(5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--images", type=int, default=4)
    a = ap.parse_args()
    api = Api(a.url)
    report: dict = {}

    st = api.req("GET", "/system/status")
    log("status", json.dumps({k: st[k] for k in ("llm", "storage", "database", "image_generation")}))

    # 1. Engine A on the door-handle sample: ADK W1 with live Gemini
    p = api.req("POST", "/samples/door_handle/load")
    run = api.req("GET", f"/projects/{p['id']}/agent-runs")[0]
    findings = api.req("GET", f"/projects/{p['id']}/audits/{run['outputs']['audit_run_id']}/findings")
    classes = {f["fmea"]["record_id"]: f["finding"]["classification"] for f in findings}
    report["w1"] = {"status": run["status"], "provider": run["provider"], "llm_calls": run["llm_calls"],
                    "tool_calls": len(run["tool_calls"]), "rejected": sum(not c["accepted"] for c in run["tool_calls"]),
                    "classes": classes}
    log("W1 door handle:", run["status"], run["provider"]["provider"], f"{run['llm_calls']} model calls,",
        f"{len(run['tool_calls'])} tool calls;", classes)

    # 2. Benchmark project: documents through W1, real images imported from the private bucket
    b = api.req("POST", "/benchmarks/mvtec_capsule/load")
    pid = b["id"]
    jobs = api.req("GET", f"/projects/{pid}/jobs")
    imp = next(j for j in jobs if j["type"] == "benchmark.import")
    api.wait_job(pid, imp["id"], "benchmark import")
    imgs = api.req("GET", f"/projects/{pid}/images")
    counts: dict = {}
    for i in imgs:
        counts[f"{i['role']}:{i['split']}"] = counts.get(f"{i['role']}:{i['split']}", 0) + 1
    report["benchmark_images"] = counts
    log("benchmark images:", counts)

    # 3. W3 defect spec (live) for the crack failure mode; engineer approval
    ass = {x["fmea_key"]: x for x in api.req("GET", f"/projects/{pid}/visual-assessments")}
    crack = ass["CAP-01"]
    report["w1_inspectability"] = {k: (v["camera_inspectable"], v["defect_category"], v["provenance"]["provider"])
                                   for k, v in ass.items()}
    log("inspectability:", report["w1_inspectability"])
    api.req("POST", f"/projects/{pid}/visual-assessments/{crack['id']}/review", json={"decision": "approve"})
    region = next(r for r in api.req("GET", f"/projects/{pid}/regions") if crack["fmea_record_id"] in r["fmea_record_ids"])
    spec = api.req("POST", f"/projects/{pid}/specs", json={"assessment_id": crack["id"], "region_id": region["id"],
                                                          "material": "hard gelatin capsule shell"})
    log("W3 spec:", spec["status"], spec["provenance"], "| appearance:", spec["appearance"][:120],
        "| size", spec["variation"]["size_min"], spec["variation"]["size_max"])
    spec = api.req("POST", f"/projects/{pid}/specs/{spec['id']}/approve")
    report["w3"] = {"provider": spec["provenance"], "appearance": spec["appearance"]}

    # 4. Gemini Image generation on a few training images + W4 live plausibility review
    train = [i["id"] for i in imgs if i["role"] == "normal" and i["split"] == "train"][: a.images]
    batch = api.req("POST", f"/projects/{pid}/generation-batches", json={
        "strategy": "fmea_guided", "spec_ids": [spec["id"]], "base_image_ids": train, "per_image": 1,
        "seed": 7, "generator": "gemini_image", "gemini_screen": True})
    job = api.wait_job(pid, batch["job_id"], "generation + W4")
    samples = api.req("GET", f"/projects/{pid}/generation-batches/{batch['id']}/samples")
    report["generation"] = {"result": job["result"], "samples": [
        {"id": s["id"], "provider": s["generator"], "structural_passed": s["structural_passed"],
         "pre_composite_outside_change": s["params"].get("pre_composite_outside_change"),
         "gemini_review": s["gemini_review"]} for s in samples]}
    for s in samples:
        rv = s["gemini_review"]
        log(f"   sample {s['id']}: {s['generator']['model']} structural={s['structural_passed']} "
            f"leak={s['params'].get('pre_composite_outside_change')} review="
            f"{None if not rv else (rv['matches_category'], rv['in_intended_region'], rv['plausible_for_material'], rv['unintended_changes'])}")

    # 5. Train a normal-only model in the cloud, evaluate on held-out real defects, W5 interpretation
    ds = api.req("POST", f"/projects/{pid}/datasets", json={"approach": "normal_only", "name": "cloud e2e"})
    m = api.req("POST", f"/projects/{pid}/models", json={"dataset_version_id": ds["id"], "name": "Cloud normal-only",
                                                        "config": {"epochs": 1}})
    api.wait_job(pid, m["job_id"], "training")
    ev = api.req("POST", f"/projects/{pid}/evaluations", json={"model_ids": [m["id"]], "recall_target": 0.9})
    api.wait_job(pid, ev["job_id"], "evaluation + W5")
    ev = api.req("GET", f"/projects/{pid}/evaluations")[0]
    met = ev["results"][m["id"]]["metrics"]
    report["evaluation"] = {k: met[k] for k in ("image_auroc", "recall", "false_reject_rate", "false_negatives",
                                                 "latency_ms_per_image")}
    log("evaluation:", report["evaluation"])
    fbs = api.req("GET", f"/projects/{pid}/inspection-feedback")
    for f in fbs:
        log(f"   W5 {f['fmea_key']}: recall {f['recall']} adequate={f['adequate']} "
            f"[{(f.get('interpretation_provenance') or {}).get('provider')}] {(f.get('interpretation') or '')[:140]}")
    report["w5"] = [{k: f.get(k) for k in ("fmea_key", "recall", "adequate", "interpretation",
                                           "interpretation_provenance")} for f in fbs]

    # 6. W6 corrective action from below-target feedback (live)
    low = next((f for f in fbs if f["adequate"] is False), None)
    if low:
        ca = api.req("POST", f"/projects/{pid}/inspection-feedback/{low['id']}/corrective-action")
        report["w6"] = {"provider": ca["provenance"], "status": ca["status"], "validation": ca["validation"],
                        "proposed_improvement": ca["current"]["proposed_improvement"]}
        log("W6 action:", ca["status"], ca["provenance"], "| valid:", ca["validation"]["passed"], "|",
            ca["current"]["proposed_improvement"][:160])
    else:
        log("W6: no below-target failure mode (no action needed)")

    # 7. Inspect one held-out real defect through the deployed model
    test_def = next(i for i in imgs if i["role"] == "real_defect")
    views = api.req("GET", f"/projects/{pid}/views")
    img_bytes = httpx.get(api.base + f"/projects/{pid}/images/{test_def['id']}/file", headers=api._headers(),
                          timeout=120).content
    insp = httpx.post(api.base + f"/projects/{pid}/inspections", headers=api._headers(), timeout=300,
                      data={"model_id": m["id"], "view_id": views[0]["id"]},
                      files={"file": ("defect.png", img_bytes, "image/png")}).json()
    report["inspection"] = {k: insp.get(k) for k in ("outcome", "score", "threshold", "latency_ms")}
    log("inspection of a held-out defect:", report["inspection"])
    report["projects"] = {"sample": p["id"], "benchmark": pid}
    out = f"cloud_e2e_{time.strftime('%Y%m%dT%H%M%S')}.json"
    open(out, "w", encoding="utf-8").write(json.dumps(report, indent=2, default=str))
    log("report written:", out)


if __name__ == "__main__":
    sys.exit(main())
