"""Public-demo guard: spend caps and admin-only endpoints when the service allows unauthenticated access.

Active only when ``FOUNDRY_PUBLIC_MODE=true``. It does not authenticate anyone; it bounds what an anonymous
visitor can cost or break:
* per-client write rate (in memory; one Cloud Run instance);
* per-client hourly and all-client daily caps on requests that call Gemini or start heavy jobs (the daily cap
  is persisted, so an instance restart does not reset it);
* a per-batch and daily cap on paid image generation (Gemini Image / Imagen);
* admin-only endpoints (bulk agent evaluation, bulk audit evaluation) and deletion of sample/benchmark projects
  require ``X-Admin-Key``.
"""

from __future__ import annotations

import hmac
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from .config import get_settings
from .db import Database
from .schemas import UsageCounter, utcnow

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# POST endpoints that call Gemini or start CPU-heavy background jobs.
COSTLY = [re.compile(p) for p in (
    r"^/api/projects/[^/]+/documents$",
    r"^/api/projects/[^/]+/agent-runs$",
    r"^/api/projects/[^/]+/audits$",
    r"^/api/projects/[^/]+/revalidations$",
    r"^/api/projects/[^/]+/findings/[^/]+/actions$",
    r"^/api/projects/[^/]+/specs$",
    r"^/api/projects/[^/]+/generation-batches$",
    r"^/api/projects/[^/]+/models$",
    r"^/api/projects/[^/]+/evaluations$",
    r"^/api/projects/[^/]+/inspections$",
    r"^/api/projects/[^/]+/inspection-feedback/[^/]+/corrective-action$",
    r"^/api/projects/[^/]+/registry-revision$",
    r"^/api/(samples|benchmarks)/[^/]+/load$",
)]
ADMIN_ONLY = [re.compile(p) for p in (r"^/api/agents/evaluate$", r"^/api/evaluation/run$")]

_lock = threading.Lock()
_windows: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def is_admin(request: Request) -> bool:
    expected = get_settings().admin_key
    given = request.headers.get("x-admin-key")
    return bool(expected and given and hmac.compare_digest(given, expected))


def client_id(request: Request) -> str:
    # Cloud Run appends the caller's address to X-Forwarded-For; the rightmost entry cannot be spoofed by the
    # client (a client-supplied header only adds entries to the left).
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def _hit(key: tuple[str, str], limit: int, window_s: float, now: float) -> bool:
    """Record a request in a sliding window; False when the limit is already reached."""
    q = _windows[key]
    while q and q[0] <= now - window_s:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def _today_id() -> str:
    return "usage_" + datetime.now(timezone.utc).strftime("%Y-%m-%d")


def consume_daily(db: Database, counter: str, amount: int, limit: int) -> int:
    """Debit a persisted all-client daily counter; raise 429 when it would exceed the limit. Returns the new value."""
    with _lock:
        doc = db.get(UsageCounter, _today_id()) or UsageCounter(id=_today_id())
        used = doc.counts.get(counter, 0)
        if used + amount > limit:
            raise HTTPException(429, f"The public demo's daily limit for {counter.replace('_', ' ')} is reached "
                                     f"({used}/{limit}). It resets at 00:00 UTC.")
        doc.counts[counter] = used + amount
        doc.updated_at = utcnow()
        db.put(doc)
        return doc.counts[counter]


def daily_usage(db: Database) -> dict[str, int]:
    doc = db.get(UsageCounter, _today_id())
    return dict(doc.counts) if doc else {}


def public_mode() -> bool:
    return get_settings().public_mode


def check_paid_images(db: Database, n_images: int) -> None:
    """Cap paid image generation for one batch (call only for Gemini Image / Imagen generators)."""
    s = get_settings()
    if not s.public_mode:
        return
    if n_images > s.public_paid_images_per_batch:
        raise HTTPException(400, f"The public demo generates at most {s.public_paid_images_per_batch} images per "
                                 f"batch with a paid image model (this batch: {n_images}). Select fewer base "
                                 f"images, or choose the local generator.")
    consume_daily(db, "paid_images", n_images, s.public_paid_images_per_day)


def require_admin_for_shared_project(request: Request, kind: str) -> None:
    if get_settings().public_mode and kind != "user" and not is_admin(request):
        raise HTTPException(403, "Sample and benchmark projects cannot be deleted on the public demo")


async def public_guard(request: Request, call_next):
    s = get_settings()
    path = request.url.path
    if not s.public_mode or not path.startswith("/api/") or request.method not in WRITE_METHODS \
            or is_admin(request):
        return await call_next(request)
    if any(p.match(path) for p in ADMIN_ONLY):
        return JSONResponse(status_code=403, content={"detail": "Admin-only on the public demo"})
    who, now = client_id(request), time.monotonic()
    with _lock:
        if not _hit((who, "write"), s.public_writes_per_minute, 60, now):
            return JSONResponse(status_code=429, content={"detail": "Too many requests; wait a minute and retry"},
                                headers={"Retry-After": "60"})
        costly = request.method == "POST" and any(p.match(path) for p in COSTLY)
        if costly and not _hit((who, "costly"), s.public_costly_per_hour, 3600, now):
            return JSONResponse(status_code=429, content={
                "detail": f"The public demo allows {s.public_costly_per_hour} AI or training requests per hour "
                          f"per visitor. Please retry later."}, headers={"Retry-After": "600"})
    if costly:
        from starlette.concurrency import run_in_threadpool

        from .db import get_db

        try:
            await run_in_threadpool(consume_daily, get_db(), "costly_requests", 1, s.public_costly_per_day)
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return await call_next(request)
