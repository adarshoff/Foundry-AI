"""Visual inspection intelligence endpoints (Engine B)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..db import Database
from ..schemas import DEFECT_CATEGORIES, FMEARecord, VisualAssessment, utcnow
from ..services.workflow import record_event, require_project
from .deps import actor_dep, db_dep

router = APIRouter(tags=["vision"])


@router.get("/projects/{project_id}/visual-assessments")
def list_assessments(project_id: str, document_id: str | None = None, db: Database = Depends(db_dep)) -> list[dict]:
    """Camera-inspectability proposals per failure mode, with the failure-mode record they refer to."""
    require_project(db, project_id)
    items = db.list(VisualAssessment, project_id=project_id, parent_id=document_id)
    out = []
    for a in items:
        fm = db.get(FMEARecord, a.fmea_record_id)
        out.append(a.model_dump(mode="json") | {"failure_mode": fm.failure_mode if fm else None,
                                                "component_id": fm.component_id if fm else None,
                                                "process_step": fm.process_step if fm else None})
    return out


class AssessmentReview(BaseModel):
    decision: Literal["approve", "reject"]
    camera_inspectable: Literal["yes", "no", "uncertain"] | None = None
    defect_category: str | None = None
    location_text: str | None = None
    note: str | None = None


@router.post("/projects/{project_id}/visual-assessments/{assessment_id}/review", response_model=VisualAssessment)
def review_assessment(project_id: str, assessment_id: str, body: AssessmentReview, db: Database = Depends(db_dep),
                      actor: str = Depends(actor_dep)):
    """Engineer approves (optionally corrected) or rejects a visual-inspectability proposal."""
    a = db.get(VisualAssessment, assessment_id)
    if a is None or a.project_id != project_id:
        raise HTTPException(404, "Assessment not found")
    if body.defect_category is not None and body.defect_category not in DEFECT_CATEGORIES:
        raise HTTPException(400, f"defect_category must be one of {DEFECT_CATEGORIES}")
    if body.camera_inspectable:
        a.camera_inspectable = body.camera_inspectable
    if body.defect_category is not None:
        a.defect_category = body.defect_category
    if body.location_text is not None:
        a.location_text = body.location_text.strip() or None
    a.status = "approved" if body.decision == "approve" else "rejected"
    a.reviewed_by, a.reviewed_at, a.review_note = actor, utcnow(), body.note
    db.put(a)
    record_event(db, project_id, "visual.reviewed",
                 f"{a.fmea_key}: visual inspectability {a.status} ({a.camera_inspectable}, {a.defect_category})",
                 actor=actor, assessment_id=a.id)
    return a
