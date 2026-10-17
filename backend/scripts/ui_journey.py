"""Click-through of the main Engine A journey in a real browser, as an anonymous visitor of a public deployment.

Creates a project in the UI, uploads an FMEA and a control plan through the file picker, runs the ADK agent
analysis (live Gemini), confirms a finding, drafts a corrective action and approves it. Every state change is
confirmed by reading the API afterwards. Screenshots per step; console errors and failed requests recorded.

Usage:  python scripts/ui_journey.py https://<service>.run.app [out_dir]
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "data" / "samples" / "door_handle"
T0 = time.time()
STEPS: list[dict] = []


def step(name, ok, detail=""):
    STEPS.append({"step": name, "ok": bool(ok), "detail": str(detail)[:300], "t": round(time.time() - T0, 1)})
    print(f"[{time.time() - T0:6.1f}s] {'PASS' if ok else 'FAIL'} {name} | {str(detail)[:200]}", flush=True)


def main() -> int:
    base = sys.argv[1].rstrip("/")
    out = Path(sys.argv[2] if len(sys.argv) > 2 else REPO / "data" / "evaluation" / "ui_journey")
    out.mkdir(parents=True, exist_ok=True)
    api = httpx.Client(base_url=base + "/api", timeout=120)
    host = urlparse(base).netloc
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: errors.append("console: " + m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
        page.on("response", lambda r: errors.append(f"http {r.status} {r.url}")
                if r.status >= 400 and urlparse(r.url).netloc == host else None)

        def shot(name):
            page.screenshot(path=str(out / f"{len(STEPS):02d}_{name}.png"), full_page=True)

        try:
            # 1. Create a project from the home page
            page.goto(base + "/", wait_until="networkidle")
            name = f"UI journey {time.strftime('%H%M%S')}"
            page.get_by_label("Project name").fill(name)
            page.get_by_role("button", name="Create project").click()
            page.wait_for_url(re.compile(r"/p/prj_[0-9a-f]+"), timeout=60_000)
            pid = re.search(r"/p/(prj_[0-9a-f]+)", page.url).group(1)
            step("create project in UI", api.get(f"/projects/{pid}").json()["name"] == name, pid)

            # 2. Upload FMEA and control plan through the file picker
            page.goto(f"{base}/p/{pid}/documents", wait_until="networkidle")
            for kind, fname in (("fmea", "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx"),
                                ("control_plan", "ControlPlan_DoorHandle_DH2210_RevA.pdf")):
                page.get_by_label("Document type").select_option(kind)
                page.get_by_label("File", exact=True).set_input_files(str(SAMPLE / fname))
                page.get_by_role("button", name=re.compile("Upload & extract")).click()
                deadline, status = time.time() + 180, None
                while time.time() < deadline:
                    docs = [d for d in api.get(f"/projects/{pid}/documents").json() if d["filename"] == fname]
                    status = docs[0]["status"] if docs else None
                    if status in ("extracted", "failed", "mapping_review"):
                        break
                    time.sleep(3)
                page.wait_for_timeout(2000)
                expect(page.locator(f"text={fname[:20]} >> visible=true").first).to_be_visible(timeout=30_000)
                step(f"upload {kind} via UI", status == "extracted", f"{fname}: {status}")
            shot("documents")

            # 3. Run the ADK agent analysis from the UI
            page.reload(wait_until="networkidle")
            page.get_by_role("button", name=re.compile("Run agent analysis")).click()
            deadline, run = time.time() + 600, None
            while time.time() < deadline:
                runs = api.get(f"/projects/{pid}/agent-runs").json()
                run = runs[0] if runs else None
                if run and run["status"] != "running":
                    break
                time.sleep(5)
            step("agent analysis via UI (live Gemini)", run and run["status"] == "completed"
                 and run["provider"]["provider"] == "gemini",
                 run and f"{run['status']} {run['provider']['provider']} calls={run['llm_calls']}")
            page.reload(wait_until="networkidle")
            expect(page.get_by_text("completed").first).to_be_visible(timeout=60_000)
            shot("agent_run")

            # 4. Open the findings and review the first documentation gap
            page.get_by_text("Open findings").first.click()
            page.wait_for_url(re.compile("/audit"), timeout=30_000)
            page.wait_for_load_state("networkidle")
            findings = api.get(f"/projects/{pid}/audits/{run['outputs']['audit_run_id']}/findings").json()
            gap = next(f for f in findings if f["finding"]["classification"] != "documented_coverage")
            page.goto(f"{base}/p/{pid}/audit?run={gap['finding']['run_id']}&finding={gap['finding']['id']}",
                      wait_until="networkidle")
            expect(page.get_by_role("heading", name=gap["fmea"]["failure_mode"]).first).to_be_visible(timeout=30_000)
            page.get_by_role("button", name=re.compile("Confirm finding")).click()
            page.wait_for_timeout(3000)
            f_now = api.get(f"/projects/{pid}/findings/{gap['finding']['id']}").json()["finding"]
            step("confirm finding via UI", f_now["review_status"] == "confirmed", gap["fmea"]["record_id"])

            # 5. Draft a corrective action (ADK W6) and approve it
            page.get_by_role("button", name=re.compile("Draft corrective action")).click()
            page.wait_for_url(re.compile("/actions"), timeout=300_000)  # the UI opens the new draft
            page.wait_for_load_state("networkidle")
            acts = api.get(f"/projects/{pid}/actions").json()
            step("draft corrective action via UI (ADK W6)", len(acts) == 1 and acts[0]["status"] == "draft",
                 acts and f"{acts[0]['provenance']} valid={acts[0]['validation']['passed']}")
            expect(page.get_by_text("Draft passed validation")).to_be_visible(timeout=30_000)
            shot("action_draft")
            page.get_by_role("button", name=re.compile("^Approve")).first.click()
            page.wait_for_timeout(3000)
            act = api.get(f"/projects/{pid}/actions").json()[0]
            step("approve action via UI (human gate)", act["status"] == "approved", act["status"])
            shot("action_approved")

            # 6. Graph and 3D viewer render for the new project
            for screen in ("graph", "viewer", ""):
                page.goto(f"{base}/p/{pid}/{screen}", wait_until="networkidle")
                page.wait_for_timeout(2500)
                shot(screen or "dashboard")
            step("graph, 3D viewer and dashboard render", True)
        except Exception as exc:
            step("journey aborted", False, f"{type(exc).__name__}: {exc}")
            shot("failure")
        browser.close()
    step("no console errors or failed requests", not errors, errors[:5])
    (out / "report.json").write_text(json.dumps({"steps": STEPS, "errors": errors}, indent=2), encoding="utf-8")
    bad = [s for s in STEPS if not s["ok"]]
    print(f"\n{len(STEPS) - len(bad)}/{len(STEPS)} steps passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
