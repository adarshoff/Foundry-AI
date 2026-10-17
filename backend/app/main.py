"""Foundry AI 3.0 — FastAPI application entry point."""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import actions, agents, audits, documents, insights, jobs, projects, vision
from .config import get_settings
from .llm import llm_status
from .public import daily_usage, public_guard
from .security import require_api_key

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("foundry")

settings = get_settings()
app = FastAPI(
    title="Foundry AI 3.0",
    version="3.0.0",
    description="Manufacturing quality assurance and visual inspection intelligence: FMEA / control-plan coverage "
                "auditing, FMEA-guided synthetic defect data, inspection model evaluation and quality feedback.",
)


@app.on_event("startup")
def _recover_jobs() -> None:
    from .db import get_db
    from .jobs import recover_interrupted

    n = recover_interrupted(get_db())
    if n:
        log.warning("%d background job(s) interrupted by the previous shutdown were marked failed", n)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.middleware("http")(public_guard)

guard = [Depends(require_api_key)]
for module in (projects, documents, audits, actions, insights, jobs, vision, agents):
    app.include_router(module.router, prefix="/api", dependencies=guard)


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok"}


@app.get("/api/system/status", tags=["system"], dependencies=guard)
def system_status():
    from .db import get_db

    s = get_settings()
    return {
        "version": app.version,
        "environment": s.environment,
        "llm": llm_status(),
        "storage": {"backend": s.storage_backend, "bucket": s.gcs_bucket if s.storage_backend == "gcs" else None},
        "database": {"backend": s.database_backend},
        "image_generation": {"provider": s.image_provider,
                             "model": s.gemini_image_model if s.image_provider == "gemini_image" else None},
        "limits": {"max_upload_mb": s.max_upload_mb, "max_model_upload_mb": s.max_model_upload_mb},
        "public_demo": ({"enabled": True, "costly_requests_per_hour": s.public_costly_per_hour,
                         "costly_requests_per_day": s.public_costly_per_day,
                         "paid_images_per_batch": s.public_paid_images_per_batch,
                         "paid_images_per_day": s.public_paid_images_per_day, "used_today": daily_usage(get_db())}
                        if s.public_mode else {"enabled": False}),
    }


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    # Log the exception class and path only; never document content.
    log.exception("Unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


# Serve the built frontend when present (single-container deployment), with SPA fallback.
_dist = settings.frontend_dist
if (_dist / "index.html").exists():
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        candidate = (_dist / path).resolve()
        if path and candidate.is_file() and _dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(_dist / "index.html")
