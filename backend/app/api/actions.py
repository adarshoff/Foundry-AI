"""Corrective-action drafting and engineer review workflow."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..db import Database
from ..llm import GeminiClient
from ..schemas import (
    ControlPlanRecord, CorrectiveAction, CorrectiveActionDraft, CoverageClass, Finding, FMEARecord, ReviewEvent, utcnow,
)
from ..services.corrective import validate_draft
from ..services.workflow import record_event, require_project
from .deps import actor_dep, db_dep, llm_dep

router = APIRouter(tags=["corrective-actions"])


def _require_action(db: Database, project_id: str, action_id: str) -> CorrectiveAction:
    ca = db.get(CorrectiveAction, action_id)
    if ca is None or ca.project_id != project_id:
        raise HTTPException(404, "Corrective action not found")
    return ca


@router.get("/projects/{project_id}/actions", response_model=list[CorrectiveAction])
def list_actions(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return list(reversed(db.list(CorrectiveAction, project_id=project_id)))


@router.post("/projects/{project_id}/findings/{finding_id}/actions", response_model=CorrectiveAction, status_code=201)
def create_action(project_id: str, finding_id: str, db: Database = Depends(db_dep),
                  llm: GeminiClient | None = Depends(llm_dep), actor: str = Depends(actor_dep)):
    finding = db.get(Finding, finding_id)
    if finding is None or finding.project_id != project_id:
        raise HTTPException(404, "Finding not found")
    if finding.classification == CoverageClass.documented:
        raise HTTPException(400, "No documentation gap was identified for this finding")
    existing = [a for a in db.list(CorrectiveAction, parent_id=finding_id) if a.status != "rejected"]
    if existing:
        raise HTTPException(409, "An open corrective action already exists for this finding")
    fm = db.get(FMEARecord, finding.fmea_record_id)
    if fm is None:
        raise HTTPException(409, "Source FMEA record no longer exists")
    # ADK Workflow 6: deterministic draft first, refined by the corrective_action_agent through a validated tool.
    from ..services.agents.quality_workflows import run_corrective_action

    _, ca = run_corrective_action(db, project_id, actor, finding=finding)
    record_event(db, project_id, "action.generated", f"Corrective-action draft created for {finding.fmea_key} "
                 f"({ca.provenance.provider})", actor=actor, action_id=ca.id, validation_passed=ca.validation.passed)
    return ca


@router.patch("/projects/{project_id}/actions/{action_id}", response_model=CorrectiveAction)
def edit_action(project_id: str, action_id: str, body: CorrectiveActionDraft, db: Database = Depends(db_dep),
                actor: str = Depends(actor_dep)):
    ca = _require_action(db, project_id, action_id)
    if ca.status == "approved":
        raise HTTPException(409, "Approved actions are locked; create a new draft to change them")
    finding = db.get(Finding, ca.finding_id)
    fm = db.get(FMEARecord, finding.fmea_record_id) if finding else None
    cps = [cp for l in (finding.links if finding else [])
           if l.relation != "unrelated" and (cp := db.get(ControlPlanRecord, l.control_id))]
    ca.current = body
    if fm:
        # Engineer edits may legitimately add confirmed values; they are flagged, not blocked.
        ca.validation = validate_draft(body, fm, cps)
    ca.status, ca.updated_at = "draft", utcnow()
    ca.history.append(ReviewEvent(action="edited", actor=actor))
    db.put(ca)
    record_event(db, project_id, "action.edited", f"Corrective action for {ca.fmea_key} edited", actor=actor,
                 action_id=ca.id)
    return ca


class Decision(BaseModel):
    decision: Literal["approve", "reject", "clarify"]
    comment: str | None = None


@router.post("/projects/{project_id}/actions/{action_id}/decision", response_model=CorrectiveAction)
def decide_action(project_id: str, action_id: str, body: Decision, db: Database = Depends(db_dep),
                  actor: str = Depends(actor_dep)):
    ca = _require_action(db, project_id, action_id)
    if ca.status == "approved":
        raise HTTPException(409, "Action already approved")
    if body.decision in ("reject", "clarify") and not (body.comment or "").strip():
        raise HTTPException(400, "A comment is required when rejecting or requesting clarification")
    status, event = {"approve": ("approved", "approved"), "reject": ("rejected", "rejected"),
                     "clarify": ("clarification_requested", "clarification_requested")}[body.decision]
    ca.status, ca.updated_at = status, utcnow()  # type: ignore[assignment]
    ca.history.append(ReviewEvent(action=event, actor=actor, comment=body.comment))  # type: ignore[arg-type]
    db.put(ca)
    record_event(db, project_id, f"action.{event}", f"Corrective action for {ca.fmea_key}: {status.replace('_', ' ')}",
                 actor=actor, action_id=ca.id, comment=body.comment)
    return ca
