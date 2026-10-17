"""Risk coverage audits, findings, engineer review and revalidation."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..db import Database
from ..llm import GeminiClient
from ..schemas import (
    AuditConfig, AuditMode, AuditRun, ControlPlanRecord, CorrectiveAction, Finding, FMEARecord, utcnow,
)
from ..services.revalidation import RevalidationReport
from ..services.workflow import (
    build_revalidation_report, execute_audit, record_event, require_project, revalidate,
)
from .deps import actor_dep, db_dep, llm_dep

router = APIRouter(tags=["audits"])


class AuditRequest(BaseModel):
    fmea_document_id: str
    control_plan_document_id: str
    mode: AuditMode = AuditMode.hybrid
    config: AuditConfig | None = None


class FindingView(BaseModel):
    finding: Finding
    fmea: FMEARecord | None
    controls: dict[str, ControlPlanRecord]
    action: CorrectiveAction | None = None


def _require_run(db: Database, project_id: str, run_id: str) -> AuditRun:
    run = db.get(AuditRun, run_id)
    if run is None or run.project_id != project_id:
        raise HTTPException(404, "Audit run not found")
    return run


def _views(db: Database, findings: list[Finding]) -> list[FindingView]:
    actions: dict[str, CorrectiveAction] = {}
    if findings:
        for ca in db.list(CorrectiveAction, project_id=findings[0].project_id):
            actions[ca.finding_id] = ca
    out = []
    for f in findings:
        controls = {}
        for link in f.links:
            cp = db.get(ControlPlanRecord, link.control_id)
            if cp:
                controls[cp.id] = cp
        out.append(FindingView(finding=f, fmea=db.get(FMEARecord, f.fmea_record_id), controls=controls,
                               action=actions.get(f.id)))
    return out


@router.post("/projects/{project_id}/audits", response_model=AuditRun, status_code=201)
def create_audit(project_id: str, body: AuditRequest, db: Database = Depends(db_dep),
                 llm: GeminiClient | None = Depends(llm_dep), actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    # Gemini reasoning for the hybrid audit runs in the ADK agent workflow (POST /agent-runs). This endpoint
    # computes the deterministic hybrid / keyword baselines and calls Gemini directly only for the LLM-only
    # baseline, whose purpose is to measure an un-orchestrated model.
    run, _ = execute_audit(db, llm if body.mode == AuditMode.llm_only else None, project_id, body.fmea_document_id,
                           body.control_plan_document_id, body.mode, body.config, actor=actor)
    return run


@router.get("/projects/{project_id}/audits", response_model=list[AuditRun])
def list_audits(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return list(reversed(db.list(AuditRun, project_id=project_id)))


@router.get("/projects/{project_id}/audits/{run_id}", response_model=AuditRun)
def get_audit(project_id: str, run_id: str, db: Database = Depends(db_dep)):
    return _require_run(db, project_id, run_id)


@router.get("/projects/{project_id}/audits/{run_id}/findings", response_model=list[FindingView])
def list_findings(project_id: str, run_id: str, db: Database = Depends(db_dep)):
    _require_run(db, project_id, run_id)
    findings = db.list(Finding, parent_id=run_id)
    findings.sort(key=lambda f: f.priority_score, reverse=True)
    return _views(db, findings)


@router.get("/projects/{project_id}/findings/{finding_id}", response_model=FindingView)
def get_finding(project_id: str, finding_id: str, db: Database = Depends(db_dep)):
    f = db.get(Finding, finding_id)
    if f is None or f.project_id != project_id:
        raise HTTPException(404, "Finding not found")
    return _views(db, [f])[0]


class ReviewRequest(BaseModel):
    status: Literal["unreviewed", "confirmed", "dismissed", "needs_info"]
    note: str | None = None


@router.post("/projects/{project_id}/findings/{finding_id}/review", response_model=Finding)
def review_finding(project_id: str, finding_id: str, body: ReviewRequest, db: Database = Depends(db_dep),
                   actor: str = Depends(actor_dep)):
    f = db.get(Finding, finding_id)
    if f is None or f.project_id != project_id:
        raise HTTPException(404, "Finding not found")
    f.review_status, f.review_note, f.reviewed_at = body.status, (body.note or None), utcnow()
    db.put(f)
    record_event(db, project_id, "finding.reviewed", f"Finding {f.fmea_key} marked '{body.status}'", actor=actor,
                 finding_id=f.id, note=body.note)
    return f


class RevalidationRequest(BaseModel):
    baseline_run_id: str
    revised_control_plan_document_id: str


class RevalidationResponse(BaseModel):
    run: AuditRun
    report: RevalidationReport


@router.post("/projects/{project_id}/revalidations", response_model=RevalidationResponse, status_code=201)
def create_revalidation(project_id: str, body: RevalidationRequest, db: Database = Depends(db_dep),
                        llm: GeminiClient | None = Depends(llm_dep), actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    run, report = revalidate(db, llm, project_id, body.baseline_run_id, body.revised_control_plan_document_id,
                             actor=actor)
    return RevalidationResponse(run=run, report=report)


@router.get("/projects/{project_id}/audits/{run_id}/comparison", response_model=RevalidationReport)
def get_comparison(project_id: str, run_id: str, db: Database = Depends(db_dep)):
    run = _require_run(db, project_id, run_id)
    if not run.baseline_run_id:
        raise HTTPException(400, "This run is not a revalidation run")
    return build_revalidation_report(db, _require_run(db, project_id, run.baseline_run_id), run)
