"""Background job status (document processing, generation, training, evaluation)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..db import Database
from ..schemas import Job
from ..services.workflow import require_project
from .deps import db_dep

router = APIRouter(tags=["jobs"])


@router.get("/projects/{project_id}/jobs", response_model=list[Job])
def list_jobs(project_id: str, active: bool = False, limit: int = 50, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    jobs = list(reversed(db.list(Job, project_id=project_id)))
    if active:
        jobs = [j for j in jobs if j.status in ("queued", "running")]
    return jobs[: max(1, min(limit, 200))]


@router.get("/projects/{project_id}/jobs/{job_id}", response_model=Job)
def get_job(project_id: str, job_id: str, db: Database = Depends(db_dep)):
    job = db.get(Job, job_id)
    if job is None or job.project_id != project_id:
        raise HTTPException(404, "Job not found")
    return job
