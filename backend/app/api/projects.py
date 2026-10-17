"""Projects, dashboard summary, audit history, sample and benchmark registries."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..db import Database
from ..public import require_admin_for_shared_project
from ..llm import GeminiClient
from ..schemas import (
    AuditEvent, AuditRun, CorrectiveAction, CoverageClass, Document, DocumentKind, Finding, Project,
    VisualAssessment,
)
from ..storage import Storage
from ..services import samples as registry
from ..services.visual import assessment_summary
from ..services.workflow import record_event, require_project
from .deps import actor_dep, db_dep, llm_dep, storage_dep

router = APIRouter(tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    description: str = ""


@router.get("/projects", response_model=list[Project])
def list_projects(db: Database = Depends(db_dep)):
    return list(reversed(db.list(Project)))


@router.post("/projects", response_model=Project, status_code=201)
def create_project(body: ProjectCreate, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Project name is required")
    project = Project(name=name[:120], description=body.description[:1000])
    db.put(project)
    record_event(db, project.id, "project.created", f"Project '{project.name}' created", actor=actor)
    return project


@router.get("/projects/{project_id}", response_model=Project)
def get_project(project_id: str, db: Database = Depends(db_dep)):
    return require_project(db, project_id)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, request: Request, db: Database = Depends(db_dep)):
    require_admin_for_shared_project(request, require_project(db, project_id).kind)
    db.delete_project(project_id)


@router.get("/projects/{project_id}/events", response_model=list[AuditEvent])
def list_events(project_id: str, limit: int = 100, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return list(reversed(db.list(AuditEvent, project_id=project_id)))[: max(1, min(limit, 500))]


@router.get("/projects/{project_id}/summary")
def project_summary(project_id: str, db: Database = Depends(db_dep)):
    """Dashboard figures, all computed from stored application data."""
    project = require_project(db, project_id)
    docs = db.list(Document, project_id=project_id)
    runs = db.list(AuditRun, project_id=project_id)
    completed = [r for r in runs if r.status == "completed"]
    latest = completed[-1] if completed else None
    findings = db.list(Finding, parent_id=latest.id) if latest else []
    actions = db.list(CorrectiveAction, project_id=project_id)
    gaps = [f for f in findings if f.classification != CoverageClass.documented]
    return {
        "project": project,
        "documents": {"total": len(docs), "fmea": sum(d.kind == DocumentKind.fmea for d in docs),
                      "control_plan": sum(d.kind == DocumentKind.control_plan for d in docs),
                      "failed": sum(d.status == "failed" for d in docs),
                      "processing": sum(d.status == "processing" for d in docs),
                      "mapping_review": sum(d.status == "mapping_review" for d in docs)},
        "visual": assessment_summary(db.list(VisualAssessment, project_id=project_id)),
        "runs": len(completed),
        "latest_run": latest,
        "failure_modes_analyzed": len(findings),
        "potential_gaps": len(gaps),
        "high_priority_gaps": sum(f.risk.high_priority for f in gaps),
        "requiring_review": sum(f.review_status == "unreviewed" for f in gaps),
        "coverage_pct": round(100 * (len(findings) - len(gaps)) / len(findings), 1) if findings else None,
        "class_counts": {c.value: sum(f.classification == c for f in findings) for c in CoverageClass},
        "actions": {s: sum(a.status == s for a in actions)
                    for s in ("draft", "approved", "rejected", "clarification_requested")},
        "recent_events": list(reversed(db.list(AuditEvent, project_id=project_id)))[:12],
    }


# ---------------------------------------------------------------------------
# Sample and benchmark projects (registry folders, loaded through the public pipeline)
# ---------------------------------------------------------------------------


@router.get("/samples")
def list_samples():
    return registry.list_registry("sample")


@router.get("/benchmarks")
def list_benchmarks():
    return registry.list_registry("benchmark")


@router.post("/samples/{sample_id}/load", response_model=Project, status_code=201)
def load_sample(sample_id: str, db: Database = Depends(db_dep), storage: Storage = Depends(storage_dep),
                llm: GeminiClient | None = Depends(llm_dep), actor: str = Depends(actor_dep)):
    return registry.load_entry(db, storage, llm, "sample", sample_id, actor)


@router.post("/benchmarks/{benchmark_id}/load", response_model=Project, status_code=201)
def load_benchmark(benchmark_id: str, db: Database = Depends(db_dep), storage: Storage = Depends(storage_dep),
                   llm: GeminiClient | None = Depends(llm_dep), actor: str = Depends(actor_dep)):
    return registry.load_entry(db, storage, llm, "benchmark", benchmark_id, actor)


@router.post("/projects/{project_id}/registry-revision", response_model=Document, status_code=201)
def upload_registry_revision(project_id: str, revision_of: str, db: Database = Depends(db_dep),
                             storage: Storage = Depends(storage_dep), llm: GeminiClient | None = Depends(llm_dep),
                             actor: str = Depends(actor_dep)):
    """Sample/benchmark projects only: upload the bundled revised document as a new revision."""
    return registry.upload_revision(db, storage, llm, project_id, revision_of, actor)
