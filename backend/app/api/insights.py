"""Knowledge graph, 3D component mapping and evaluation endpoints."""

from __future__ import annotations

import json
import time
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel

from ..config import get_settings
from ..db import Database
from ..llm import GeminiClient, llm_status
from ..schemas import (
    AuditRun, ComponentMapping, ControlPlanRecord, CorrectiveAction, DatasetVersion, DefectSpec, Document,
    DocumentKind, Finding, FMEARecord, InspectionFeedback, InspectionModel, ModelAsset, utcnow,
)
from ..security import MODEL_TYPES, validate_upload
from ..storage import Storage
from ..services import graph as kg
from ..services.components import glb_node_names, propose_mappings
from ..services.evaluation import evaluate_modes, extraction_accuracy, load_reference, save_report
from ..services.extraction import extract_document
from ..services.workflow import record_event, require_project
from .deps import actor_dep, db_dep, llm_dep, storage_dep

router = APIRouter(tags=["insights"])


def _latest_run(db: Database, project_id: str, run_id: str | None) -> AuditRun | None:
    if run_id:
        run = db.get(AuditRun, run_id)
        if run is None or run.project_id != project_id:
            raise HTTPException(404, "Audit run not found")
        return run
    runs = [r for r in db.list(AuditRun, project_id=project_id) if r.status == "completed"]
    return runs[-1] if runs else None


# ---------------------------------------------------------------------------
# Knowledge graph
# ---------------------------------------------------------------------------


@router.get("/projects/{project_id}/graph")
def get_graph(project_id: str, run_id: str | None = None, focus: str | None = None, depth: int = 2,
              db: Database = Depends(db_dep)):
    require_project(db, project_id)
    run = _latest_run(db, project_id, run_id)
    if run is None:
        return {"run_id": None, "nodes": [], "edges": [], "stats": {}}
    findings = db.list(Finding, parent_id=run.id)
    fmeas = {r.id: r for r in db.list(FMEARecord, parent_id=run.fmea_document_id)}
    controls = {r.id: r for r in db.list(ControlPlanRecord, parent_id=run.control_plan_document_id)}
    actions = [a for a in db.list(CorrectiveAction, project_id=project_id) if a.run_id == run.id]
    g = kg.build_graph(findings, fmeas, controls, actions)
    kg.add_vision(g, db.list(DefectSpec, project_id=project_id), db.list(DatasetVersion, project_id=project_id),
                  db.list(InspectionModel, project_id=project_id), db.list(InspectionFeedback, project_id=project_id))
    if focus:
        g = kg.focus(g, focus, max(1, min(depth, 4)))
    return {"run_id": run.id, **kg.to_payload(g)}


# ---------------------------------------------------------------------------
# 3D model and component mapping
# ---------------------------------------------------------------------------


@router.get("/projects/{project_id}/model", response_model=ModelAsset | None)
def get_model(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    assets = db.list(ModelAsset, project_id=project_id)
    return assets[-1] if assets else None


@router.get("/projects/{project_id}/model/file")
def get_model_file(project_id: str, db: Database = Depends(db_dep), storage: Storage = Depends(storage_dep)):
    require_project(db, project_id)
    assets = db.list(ModelAsset, project_id=project_id)
    if not assets:
        raise HTTPException(404, "No 3D model uploaded for this project")
    return Response(storage.load(assets[-1].storage_uri), media_type="model/gltf-binary",
                    headers={"Cache-Control": "private, max-age=300"})


@router.post("/projects/{project_id}/model", response_model=ModelAsset, status_code=201)
async def upload_model(project_id: str, file: UploadFile = File(...), db: Database = Depends(db_dep),
                       storage: Storage = Depends(storage_dep), actor: str = Depends(actor_dep)):
    require_project(db, project_id)
    limit = get_settings().max_model_upload_mb
    upload = validate_upload(file.filename or "model.glb", await file.read(limit * 1024 * 1024 + 1),
                             allowed=MODEL_TYPES, max_mb=limit)
    uri = storage.save(f"projects/{project_id}/models/{upload.filename}", upload.data, upload.content_type)
    asset = ModelAsset(project_id=project_id, filename=upload.filename, storage_uri=uri, size_bytes=len(upload.data),
                       sha256=upload.sha256)
    db.put(asset)
    record_event(db, project_id, "model.uploaded", f"3D model '{upload.filename}' uploaded", actor=actor)
    proposed = propose_mappings(db, project_id, glb_node_names(upload.data), actor)
    if proposed:
        record_event(db, project_id, "components.proposed",
                     f"{len(proposed)} component mapping(s) proposed from the model's part names; engineer approval "
                     "required", actor="system")
    return asset


@router.post("/projects/{project_id}/component-mappings/propose", response_model=list[ComponentMapping])
def propose(project_id: str, db: Database = Depends(db_dep), storage: Storage = Depends(storage_dep),
            actor: str = Depends(actor_dep)):
    """Propose links for unmapped components from the current model's part names (status "proposed")."""
    require_project(db, project_id)
    assets = db.list(ModelAsset, project_id=project_id)
    if not assets:
        raise HTTPException(409, "Upload a 3D model (.glb) first")
    return propose_mappings(db, project_id, glb_node_names(storage.load(assets[-1].storage_uri)), actor)


@router.post("/projects/{project_id}/component-mappings/approve-proposed", response_model=list[ComponentMapping])
def approve_proposed(project_id: str, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    """Engineer approves every proposed mapping at once (each stays individually reversible)."""
    require_project(db, project_id)
    approved = []
    for m in db.list(ComponentMapping, project_id=project_id):
        if m.status == "proposed":
            m.status, m.approved_by, m.approved_at = "approved", actor, utcnow()
            db.put(m)
            approved.append(m)
    record_event(db, project_id, "components.mapped", f"{len(approved)} proposed mapping(s) approved", actor=actor)
    return approved


@router.get("/projects/{project_id}/components")
def list_components(project_id: str, run_id: str | None = None, db: Database = Depends(db_dep)):
    """Component IDs found in extracted FMEA records, with mapping status and latest findings."""
    require_project(db, project_id)
    run = _latest_run(db, project_id, run_id)
    fmea_docs = [d for d in db.list(Document, project_id=project_id) if d.kind == DocumentKind.fmea]
    doc_ids = [run.fmea_document_id] if run else [d.id for d in fmea_docs]
    records = [r for d in doc_ids for r in db.list(FMEARecord, parent_id=d)]
    findings = db.list(Finding, parent_id=run.id) if run else []
    mappings = {m.component_id: m for m in db.list(ComponentMapping, project_id=project_id)}
    by_comp: dict[str, dict] = {}
    for r in records:
        if not r.component_id:
            continue
        entry = by_comp.setdefault(r.component_id, {"component_id": r.component_id, "mapping": mappings.get(r.component_id),
                                                    "findings": []})
        entry["findings"].extend(f.id for f in findings if f.fmea_record_id == r.id)
    unmapped_records = sum(1 for r in records if not r.component_id)
    return {"run_id": run.id if run else None, "components": list(by_comp.values()),
            "records_without_component_id": unmapped_records}


@router.get("/projects/{project_id}/component-mappings", response_model=list[ComponentMapping])
def list_mappings(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return db.list(ComponentMapping, project_id=project_id)


class MappingRequest(BaseModel):
    component_id: str
    mesh_name: str
    label: str = ""
    status: Literal["proposed", "approved"] = "approved"


@router.put("/projects/{project_id}/component-mappings", response_model=ComponentMapping)
def upsert_mapping(project_id: str, body: MappingRequest, db: Database = Depends(db_dep),
                   actor: str = Depends(actor_dep)):
    """Engineer-defined link between a document component ID and a mesh node in the 3D asset."""
    require_project(db, project_id)
    if not body.component_id.strip() or not body.mesh_name.strip():
        raise HTTPException(400, "component_id and mesh_name are required")
    existing = next((m for m in db.list(ComponentMapping, project_id=project_id)
                     if m.component_id == body.component_id), None)
    mapping = existing or ComponentMapping(project_id=project_id, component_id=body.component_id, mesh_name="")
    mapping.mesh_name, mapping.label, mapping.status = body.mesh_name.strip(), body.label, body.status
    mapping.approved_by = actor if body.status == "approved" else None
    mapping.approved_at = utcnow() if body.status == "approved" else None
    db.put(mapping)
    record_event(db, project_id, "components.mapped",
                 f"Component {body.component_id} → mesh '{body.mesh_name}' ({body.status})", actor=actor)
    return mapping


@router.delete("/projects/{project_id}/component-mappings/{mapping_id}", status_code=204)
def delete_mapping(project_id: str, mapping_id: str, db: Database = Depends(db_dep), actor: str = Depends(actor_dep)):
    m = db.get(ComponentMapping, mapping_id)
    if m is None or m.project_id != project_id:
        raise HTTPException(404, "Mapping not found")
    db.delete(ComponentMapping, mapping_id)
    record_event(db, project_id, "components.unmapped", f"Mapping for {m.component_id} removed", actor=actor)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def run_evaluation(llm: GeminiClient | None) -> dict:
    """Extract and audit every labelled reference set with each available system."""
    settings = get_settings()
    ref_root = settings.evaluation_dir / "reference"
    sets = []
    for ref_path in sorted(ref_root.glob("*/reference.json")):
        reference = load_reference(ref_path)
        folder = ref_path.parent
        started = time.perf_counter()
        extracted = {}
        for kind, fname in ((DocumentKind.fmea, reference.fmea_file), (DocumentKind.control_plan,
                                                                      reference.control_plan_file)):
            data = (folder / fname).read_bytes()
            doc = Document(project_id="evaluation", kind=kind, filename=fname, content_type="", size_bytes=len(data),
                           sha256="", storage_uri="")
            file_type = "pdf" if fname.lower().endswith(".pdf") else "xlsx"
            records, summary, _ = extract_document(doc, data, file_type, llm)
            extracted[kind] = (records, summary)
        fmeas, fsum = extracted[DocumentKind.fmea]
        cps, csum = extracted[DocumentKind.control_plan]
        sets.append({
            "name": reference.name,
            "label_status": reference.label_status,
            "items": len(reference.labels),
            "extraction": {
                "fmea": {"file": reference.fmea_file, "method": fsum.method,
                         **extraction_accuracy(fmeas, reference.extraction_reference.get("fmea", []))},
                "control_plan": {"file": reference.control_plan_file, "method": csum.method,
                                 **extraction_accuracy(cps, reference.extraction_reference.get("control_plan", []))},
                "duration_ms": int((time.perf_counter() - started) * 1000),
            },
            "systems": evaluate_modes("evaluation", fmeas, cps, reference, llm),  # type: ignore[arg-type]
        })
    report = {"generated_at": utcnow().isoformat(), "llm": llm_status(), "sets": sets,
              "note": "All metrics are measured by executing the pipeline on labelled synthetic reference data. "
                      "Reference labels are demo data and have not been reviewed by a qualified specialist."}
    save_report(report, settings.evaluation_results_dir)
    return report


@router.post("/evaluation/run")
def evaluation_run(llm: GeminiClient | None = Depends(llm_dep)):
    return run_evaluation(llm)


@router.get("/evaluation/latest")
def evaluation_latest():
    path = get_settings().evaluation_results_dir / "latest.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("/evaluation/vision/latest")
def vision_benchmark_latest():
    """Latest controlled real-defect benchmark report written by scripts/run_vision_benchmark.py."""
    path = get_settings().evaluation_dir / "vision_results" / "latest.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
