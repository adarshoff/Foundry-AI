"""ADK multi-agent workflows: execution, status, catalog and evaluation."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..db import Database
from ..jobs import get_runner
from ..schemas import AgentRun, Job
from ..services.agents.document_workflow import WORKFLOW as DOC_WORKFLOW, run_document_to_findings
from ..services.agents.runtime import adk_version, agent_model, load_agent_run, model_provenance, with_counts
from ..services.workflow import require_document, require_project
from ..storage import Storage
from .deps import actor_dep, db_dep, storage_dep

router = APIRouter(tags=["agents"])

CATALOG = [
    {"workflow": DOC_WORKFLOW, "status": "implemented",
     "agents": ["schema_mapper", "inspectability_assessor", "relation_judge", "finding_explainer"],
     "description": "Uploaded FMEA + control plan → column interpretation → visual inspectability → coverage "
                    "relations → deterministic classification → grounded explanations → findings"},
    {"workflow": "defect_specification", "status": "implemented", "agents": ["defect_spec_agent"],
     "description": "Approved failure mode + region → synthetic-defect specification (engineer approval gate)"},
    {"workflow": "plausibility_review", "status": "implemented", "agents": ["plausibility_reviewer"],
     "description": "Synthetic sample screening after deterministic Stage-A checks"},
    {"workflow": "performance_feedback", "status": "implemented", "agents": ["performance_interpreter"],
     "description": "Interpretation of measured real-defect performance per failure mode"},
    {"workflow": "corrective_action", "status": "implemented", "agents": ["corrective_action_agent"],
     "description": "Draft corrective actions and revalidation support (engineer approval gate)"},
]


@router.get("/agents/catalog")
def catalog():
    model = agent_model()
    return {"adk_version": adk_version(), "model": model_provenance(model).model_dump(), "workflows": CATALOG}


class AgentRunRequest(BaseModel):
    workflow: Literal["document_to_findings"] = "document_to_findings"
    fmea_document_id: str
    control_plan_document_id: str


@router.post("/projects/{project_id}/agent-runs", response_model=AgentRun, status_code=201)
def start_agent_run(project_id: str, body: AgentRunRequest, db: Database = Depends(db_dep),
                    storage: Storage = Depends(storage_dep), actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    for did in (body.fmea_document_id, body.control_plan_document_id):
        if require_document(db, project_id, did).status == "processing":
            raise HTTPException(409, "A selected document is still being processed")
    model = agent_model()
    run = AgentRun(project_id=project_id, workflow=body.workflow, created_by=actor, provider=model_provenance(model),
                   adk_version=adk_version(),
                   inputs={"fmea_document_id": body.fmea_document_id,
                           "control_plan_document_id": body.control_plan_document_id})
    job = Job(project_id=project_id, type="agents.document_to_findings", subject_id=run.id, created_by=actor,
              stage="Queued")
    run.outputs["job_id"] = job.id
    db.put(run)
    get_runner().submit(db, job, lambda ctx: {"agent_run_id": run_document_to_findings(
        db, storage, project_id, body.fmea_document_id, body.control_plan_document_id, actor, ctx,
        agent_run=db.get(AgentRun, run.id)).id})
    return db.get(AgentRun, run.id) or run


@router.get("/projects/{project_id}/agent-runs", response_model=list[AgentRun])
def list_agent_runs(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    # Without tool calls (they can number thousands); GET /agent-runs/{id} returns them.
    return [with_counts(r) for r in reversed(db.list(AgentRun, project_id=project_id))]


@router.get("/projects/{project_id}/agent-runs/{run_id}", response_model=AgentRun)
def get_agent_run(project_id: str, run_id: str, db: Database = Depends(db_dep)):
    run = load_agent_run(db, run_id)
    if run is None or run.project_id != project_id:
        raise HTTPException(404, "Agent run not found")
    return run


@router.post("/agents/evaluate")
def evaluate_agents():
    """Run Workflow 1 on every labelled reference set (isolated databases) and score quality + tool usage."""
    from ..services.agents.evaluation import evaluate_reference_sets

    return evaluate_reference_sets()
