"""Asynchronous job runner.

Long-running work (document processing, defect generation, model training, evaluation) runs as a ``Job``
whose status, stage and progress are persisted so the UI can poll them. The default runner is an in-process
thread pool; ``inline`` mode runs jobs synchronously (tests, CLI scripts). The interface is deliberately small
so it can be backed by Cloud Tasks / Cloud Run Jobs without changing callers.
"""

from __future__ import annotations

import logging
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .db import Database
from .schemas import Job, utcnow

log = logging.getLogger("foundry.jobs")


class JobContext:
    """Handed to job functions to report progress. Writes are throttled to stage/progress changes."""

    def __init__(self, db: Database, job: Job):
        self.db = db
        self.job = job

    def update(self, stage: str | None = None, progress: float | None = None, **result: Any) -> None:
        if stage is not None:
            self.job.stage = stage
        if progress is not None:
            self.job.progress = max(0.0, min(1.0, progress))
        if result:
            self.job.result.update(result)
        self.db.put(self.job)


JobFn = Callable[[JobContext], dict[str, Any] | None]


class JobRunner:
    def __init__(self, mode: str = "thread", max_workers: int = 2):
        self.mode = mode
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="foundry-job") \
            if mode == "thread" else None
        self._lock = threading.Lock()

    def submit(self, db: Database, job: Job, fn: JobFn) -> Job:
        db.put(job)
        if self._pool is None:
            _execute(db, job, fn)
        else:
            self._pool.submit(_execute, db, job, fn)
        return job


def _execute(db: Database, job: Job, fn: JobFn) -> None:
    ctx = JobContext(db, job)
    job.status, job.started_at = "running", utcnow()
    db.put(job)
    try:
        result = fn(ctx) or {}
        job.result.update(result)
        job.status, job.progress = "succeeded", 1.0
        job.stage = job.stage or "done"
    except Exception as exc:  # job failures are recorded, never raised into the request thread
        job.status, job.error = "failed", f"{type(exc).__name__}: {str(exc)[:500]}"
        log.warning("job failed id=%s type=%s err=%s", job.id, job.type, type(exc).__name__)
        log.debug("".join(traceback.format_exception(exc)))
    job.finished_at = utcnow()
    db.put(job)


def wait_for(db: Database, job_ids: list[str], timeout_s: float = 300.0, poll_s: float = 0.2) -> list[Job]:
    """Block until the given jobs finish (used by request handlers that need a job's result, never by jobs)."""
    import time

    deadline = time.monotonic() + timeout_s
    while True:
        jobs = [db.get(Job, j) for j in job_ids]
        if all(j is None or j.status in ("succeeded", "failed") for j in jobs):
            return [j for j in jobs if j is not None]
        if time.monotonic() > deadline:
            raise TimeoutError("Timed out waiting for background jobs")
        time.sleep(poll_s)


def recover_interrupted(db: Database) -> int:
    """Mark jobs left running by a previous process as failed (the in-process runner cannot resume them)."""
    n = 0
    for job in db.list(Job):
        if job.status in ("queued", "running"):
            job.status, job.error, job.finished_at = "failed", "Interrupted by a server restart", utcnow()
            db.put(job)
            n += 1
    return n


_runner: JobRunner | None = None


def get_runner() -> JobRunner:
    global _runner
    if _runner is None:
        from .config import get_settings

        s = get_settings()
        _runner = JobRunner(s.job_mode, s.job_workers)
    return _runner


def set_runner(runner: JobRunner | None) -> None:
    global _runner
    _runner = runner
