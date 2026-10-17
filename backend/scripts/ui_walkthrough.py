"""Browser walkthrough of a Foundry deployment (Playwright + Chromium).

Visits every screen for the given projects, records console errors, uncaught page errors and failed requests,
and saves a full-page screenshot per screen. Read-only: it does not trigger generation, training or agent runs.

Usage:  python scripts/ui_walkthrough.py https://<service>.run.app <sample_project_id> <benchmark_project_id> [out_dir]
Auth:   Cloud Run identity token from `gcloud auth print-identity-token`, attached ONLY to the service's own host.
        Set NO_AUTH=1 to browse as an anonymous visitor (public deployment).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

PAGES = [
    ("projects", "/", None),
    ("evaluation", "/evaluation", None),
    ("dashboard", "/p/{pid}", None),
    ("documents", "/p/{pid}/documents", None),
    ("audit", "/p/{pid}/audit", None),
    ("graph", "/p/{pid}/graph", None),
    ("viewer", "/p/{pid}/viewer", None),
    ("actions", "/p/{pid}/actions", None),
    ("studio", "/p/{bid}/studio", None),
    ("models", "/p/{bid}/models", None),
    ("inspect", "/p/{bid}/inspect", None),
]


def main() -> int:
    base, pid, bid = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
    out = Path(sys.argv[4] if len(sys.argv) > 4 else "ui_walkthrough")
    out.mkdir(parents=True, exist_ok=True)
    host = urlparse(base).netloc
    token = None if os.environ.get("NO_AUTH") == "1" else         subprocess.check_output("gcloud auth print-identity-token", shell=True, text=True).strip()
    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})

        def add_auth(route, request):
            if urlparse(request.url).netloc == host:
                route.continue_(headers={**request.headers, "authorization": f"Bearer {token}"})
            else:
                route.continue_()

        if token:
            ctx.route("**/*", add_auth)
        page = ctx.new_page()
        cur: dict[str, list] = {"console": [], "errors": [], "failed": []}
        page.on("console", lambda m: cur["console"].append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: cur["errors"].append(str(e)))
        page.on("response", lambda r: cur["failed"].append(f"{r.status} {r.url}")
                if r.status >= 400 and urlparse(r.url).netloc == host else None)
        for name, path, _ in PAGES:
            console, failed, errors = [], [], []
            cur.update(console=console, errors=errors, failed=failed)
            url = base + path.format(pid=pid, bid=bid)
            started = time.time()
            page.goto(url, wait_until="networkidle", timeout=120_000)
            page.wait_for_timeout(2500)  # let lazy charts / 3D / graph settle
            shot = out / f"{name}.png"
            page.screenshot(path=str(shot), full_page=True)
            heading = page.locator("h1").first.inner_text(timeout=5000) if page.locator("h1").count() else ""
            results.append({"page": name, "url": url, "seconds": round(time.time() - started, 1), "h1": heading,
                            "console_errors": console[:10], "page_errors": errors[:10], "failed_requests": failed[:10],
                            "screenshot": str(shot)})
            print(f"{name:11s} {results[-1]['seconds']:5.1f}s  h1={heading[:60]!r}  console={len(console)} "
                  f"pageerr={len(errors)} failed={len(failed)}", flush=True)
        browser.close()
    (out / "report.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    bad = [r for r in results if r["console_errors"] or r["page_errors"] or r["failed_requests"]]
    print(f"\n{len(results) - len(bad)}/{len(results)} pages clean")
    for r in bad:
        print(" -", r["page"], r["page_errors"][:2], r["failed_requests"][:3], r["console_errors"][:3])
    return 0


if __name__ == "__main__":
    sys.exit(main())
