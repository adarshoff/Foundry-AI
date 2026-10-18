"""Run the LED headlamp test kit (data/test_uploads/led_headlamp) end to end on a DEPLOYED Foundry service.

Same API calls as the UI: create project -> upload PFMEA + control plan rev A -> engineer column review (the
"Requirement" column) -> ADK agent analysis (live Gemini) -> score against labels.csv -> confirm a finding ->
W6 corrective action -> approve -> upload rev B -> revalidation -> 3D model + approved component mappings.

Usage:  python scripts/run_test_kit.py https://<service>.run.app [--name "LED Headlamp HL-500"]
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "data" / "test_uploads" / "led_headlamp"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_test_upload import MAPPING, PARTS  # noqa: E402

T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--name", default="LED Headlamp HL-500")
    a = ap.parse_args()
    key = subprocess.check_output("gcloud secrets versions access latest --secret foundry-admin-key", shell=True,
                                  text=True).strip()
    base = a.url.rstrip("/") + "/api"
    h = httpx.Client(timeout=900, headers={"X-Admin-Key": key, "X-User": "A. Sharma (Quality Engineer)"})

    def req(method, path, **kw):
        r = h.request(method, base + path, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    def upload(pid, kind, fname, rev=None):
        t = time.time()
        with open(KIT / fname, "rb") as fh:
            d = req("POST", f"/projects/{pid}/documents", data={"kind": kind, **({"revision_of": rev} if rev else {})},
                    files={"file": (fname, fh)})
        while d["status"] == "processing":
            time.sleep(4)
            d = req("GET", f"/projects/{pid}/documents/{d['id']}")
        n = len(req("GET", f"/projects/{pid}/documents/{d['id']}/records"))
        log(f"{fname}: {d['status']}, {n} records, {time.time() - t:.0f} s")
        return d

    report: dict = {}
    pid = req("POST", "/projects", json={"name": a.name, "description": "Production-size test: LED headlamp "
                                         "HL-500 PFMEA (106 pages) and control plan (108 pages). Synthetic test data."})["id"]
    report["project_id"] = pid
    log("project", pid)
    fmea = upload(pid, "fmea", "PFMEA_LED_Headlamp_HL500.pdf")
    if fmea["status"] == "mapping_review":
        m = req("GET", f"/projects/{pid}/documents/{fmea['id']}/schema-mapping")
        review = [c for c in m["columns"] if c["status"] == "needs_review"]
        log("column review requested for:", [c["header"] for c in review], "-> engineer sets them to 'not extracted'")
        fmea = req("PUT", f"/projects/{pid}/documents/{fmea['id']}/schema-mapping", json={
            "decisions": [{"table": c["table"], "column": c["column"], "field": None} for c in review],
            "remember": True})
        log("after review:", fmea["status"])
    cp_a = upload(pid, "control_plan", "ControlPlan_LED_Headlamp_HL500_RevA.pdf")

    t = time.time()
    run = req("POST", f"/projects/{pid}/agent-runs", json={"fmea_document_id": fmea["id"],
                                                          "control_plan_document_id": cp_a["id"]})
    last = None
    while True:
        r = next(x for x in req("GET", f"/projects/{pid}/agent-runs") if x["id"] == run["id"])
        if r["progress"] != last and r["progress"] and r["progress"].split(":")[1].strip().split("/")[0][-2:] == "00":
            log("  ", r["progress"])
        last = r["progress"]
        if r["status"] != "running":
            break
        time.sleep(10)
    log(f"agent analysis {r['status']} in {(time.time() - t) / 60:.1f} min; {r['provider']['provider']}; "
        f"model calls {r['llm_calls']}, tool calls {r['tool_call_count']}, rejected {r['rejected_tool_calls']}, "
        f"rounds {r['loop_rounds']}")
    audit_id = r["outputs"]["audit_run_id"]
    findings = req("GET", f"/projects/{pid}/audits/{audit_id}/findings")
    labels = {row["Item No."]: row for row in csv.DictReader(open(KIT / "labels.csv", encoding="utf-8"))}
    classes: dict = {}
    agree = 0
    by_label: dict = {}
    for f in findings:
        cls = f["finding"]["classification"]
        classes[cls] = classes.get(cls, 0) + 1
        exp = labels.get(f["finding"]["fmea_key"], {}).get("Expected finding")
        ok = (cls == "documented_coverage") == (exp == "documented")
        agree += ok
        by_label.setdefault(exp, [0, 0])
        by_label[exp][0] += ok
        by_label[exp][1] += 1
    fallback = sum(any(i["code"] == "judge_unavailable" for i in f["finding"]["issues"]) for f in findings)
    log(f"findings {len(findings)}: {classes}")
    log(f"documented-vs-gap agreement with labels.csv: {agree}/{len(findings)} = {agree / len(findings):.1%}; "
        f"per expected label (right/total): {by_label}; judged by rules fallback: {fallback}")
    report |= {"findings": len(findings), "classes": classes, "agreement": agree, "by_label": by_label,
               "fallback": fallback, "agent_minutes": round((time.time() - t) / 60, 1), "llm_calls": r["llm_calls"],
               "tool_calls": r["tool_call_count"], "rejected": r["rejected_tool_calls"]}

    gap = next((f for f in findings if f["finding"]["classification"] != "documented_coverage"
                and labels.get(f["finding"]["fmea_key"], {}).get("Expected finding") == "no_control"), None)
    if gap:
        fid = gap["finding"]["id"]
        req("POST", f"/projects/{pid}/findings/{fid}/review", json={"status": "confirmed",
                                                                    "note": "No control in the control plan."})
        ca = req("POST", f"/projects/{pid}/findings/{fid}/actions")
        log(f"W6 action for {gap['finding']['fmea_key']} ({gap['fmea']['failure_mode'][:60]}): "
            f"{ca['provenance']['provider']}, valid={ca['validation']['passed']} | "
            f"{ca['current']['proposed_improvement'][:160]}")
        ca = req("POST", f"/projects/{pid}/actions/{ca['id']}/decision", json={"decision": "approve",
                                                                              "comment": "Approved."})
        log("action", ca["status"])

    cp_b = upload(pid, "control_plan", "ControlPlan_LED_Headlamp_HL500_RevB.pdf", rev=cp_a["id"])
    t = time.time()
    rv = req("POST", f"/projects/{pid}/revalidations", json={"baseline_run_id": audit_id,
                                                            "revised_control_plan_document_id": cp_b["id"]})
    rep = rv["report"]
    log(f"revalidation ({(time.time() - t) / 60:.1f} min): coverage {rep.get('coverage_before_pct')} % -> "
        f"{rep.get('coverage_after_pct')} %")
    report["revalidation"] = {k: v for k, v in rep.items() if isinstance(v, (int, float, str))}

    with open(KIT / "led_headlamp_hl500.glb", "rb") as fh:
        req("POST", f"/projects/{pid}/model", files={"file": ("led_headlamp_hl500.glb", fh)})
    for pn, mesh in MAPPING:
        req("PUT", f"/projects/{pid}/component-mappings", json={"component_id": pn, "mesh_name": mesh,
                                                               "label": PARTS[pn][0], "status": "approved"})
    g = req("GET", f"/projects/{pid}/graph")
    log(f"3D model + {len(MAPPING)} approved part mappings; graph {len(g['nodes'])} nodes, {len(g['edges'])} edges")
    (ROOT / "data" / "evaluation" / "test_kit_run.json").write_text(json.dumps(report, indent=1, default=str),
                                                                  encoding="utf-8")
    log("done:", a.url.rstrip("/") + f"/p/{pid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
