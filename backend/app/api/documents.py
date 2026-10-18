"""Document upload, extracted records and engineer corrections."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from ..config import get_settings
from ..db import Database
from ..llm import GeminiClient
from ..schemas import (
    CONTROL_PLAN_FIELDS, FMEA_FIELDS, SCORE_FIELDS, ControlPlanRecord, Document, DocumentKind, FMEARecord,
)
from ..security import DOCUMENT_TYPES, validate_upload
from ..storage import Storage
from ..services.extraction import detect_kind, schema_fields
from ..services.workflow import (
    confirm_mapping, ingest_document, record_event, records_for, require_document, require_project,
)
from .deps import actor_dep, db_dep, llm_dep, storage_dep

router = APIRouter(tags=["documents"])


@router.get("/projects/{project_id}/documents", response_model=list[Document])
def list_documents(project_id: str, db: Database = Depends(db_dep)):
    require_project(db, project_id)
    return db.list(Document, project_id=project_id)


@router.post("/projects/{project_id}/documents", response_model=Document, status_code=201)
async def upload_document(project_id: str, file: UploadFile = File(...),
                          kind: Literal["auto", "fmea", "control_plan"] = Form("auto"),
                          revision_of: str | None = Form(default=None), db: Database = Depends(db_dep),
                          storage: Storage = Depends(storage_dep), llm: GeminiClient | None = Depends(llm_dep),
                          actor: str = Depends(actor_dep)):
    """``kind="auto"`` detects FMEA vs control plan from the header rows. A chosen kind that clearly contradicts
    the headers is refused, so a control plan is never extracted as an FMEA (or the reverse)."""
    require_project(db, project_id)
    limit = get_settings().max_upload_mb
    data = await file.read(limit * 1024 * 1024 + 1)
    upload = validate_upload(file.filename or "upload", data, allowed=DOCUMENT_TYPES, max_mb=limit)
    detected, evidence = await run_in_threadpool(detect_kind, upload.data, upload.file_type)
    label = {DocumentKind.fmea: "an FMEA", DocumentKind.control_plan: "a control plan"}
    if kind == "auto":
        if detected is None:
            raise HTTPException(422, "Could not tell from the column headers whether this is an FMEA or a control "
                                     "plan. Choose the document type and upload again.")
        chosen = detected
    else:
        chosen = DocumentKind(kind)
        if detected is not None and detected != chosen:
            cols = ", ".join(f.replace("_", " ") for f in evidence[detected.value][:5])
            raise HTTPException(422, f"This file looks like {label[detected]} (its headers contain: {cols}), "
                                     f"but it was uploaded as {label[chosen]}. Choose "
                                     f"'{'Control plan' if detected == DocumentKind.control_plan else 'Process FMEA'}'"
                                     " or 'Auto-detect' and upload again.")
    return ingest_document(db, storage, llm, project_id, chosen, upload, revision_of=revision_of or None, actor=actor)


@router.get("/projects/{project_id}/documents/{document_id}", response_model=Document)
def get_document(project_id: str, document_id: str, db: Database = Depends(db_dep)):
    return require_document(db, project_id, document_id)


@router.get("/projects/{project_id}/documents/{document_id}/file")
def download_document(project_id: str, document_id: str, db: Database = Depends(db_dep),
                      storage: Storage = Depends(storage_dep)):
    doc = require_document(db, project_id, document_id)
    return Response(storage.load(doc.storage_uri), media_type=doc.content_type,
                    headers={"Content-Disposition": f'inline; filename="{doc.filename}"',
                             "Cache-Control": "private, no-store"})


@router.get("/projects/{project_id}/documents/{document_id}/records")
def list_records(project_id: str, document_id: str, db: Database = Depends(db_dep)) -> list[dict[str, Any]]:
    doc = require_document(db, project_id, document_id)
    return [r.model_dump(mode="json") for r in records_for(db, doc)]


@router.get("/projects/{project_id}/documents/{document_id}/schema-mapping")
def get_schema_mapping(project_id: str, document_id: str, db: Database = Depends(db_dep)) -> dict[str, Any]:
    """Proposed / confirmed interpretation of every source column, with sample values as evidence."""
    doc = require_document(db, project_id, document_id)
    return {
        "document_id": doc.id, "kind": doc.kind.value, "status": doc.status,
        "allowed_fields": schema_fields(doc.kind),
        "columns": [c.model_dump() for c in doc.schema_mapping],
        "review_reasons": doc.extraction.review_reasons if doc.extraction else [],
        "confirmed_by": doc.mapping_confirmed_by,
    }


class ColumnDecision(BaseModel):
    table: str
    column: int
    field: str | None


class MappingReview(BaseModel):
    decisions: list[ColumnDecision] = []
    remember: bool = True  # store header interpretations for later uploads in this project


@router.put("/projects/{project_id}/documents/{document_id}/schema-mapping", response_model=Document)
def review_schema_mapping(project_id: str, document_id: str, body: MappingReview, db: Database = Depends(db_dep),
                          storage: Storage = Depends(storage_dep), llm: GeminiClient | None = Depends(llm_dep),
                          actor: str = Depends(actor_dep)):
    """Engineer confirms or edits the column mapping; records are re-extracted from the stored file."""
    require_project(db, project_id)
    decisions = {(d.table, d.column): (d.field or None) for d in body.decisions}
    return confirm_mapping(db, storage, llm, project_id, document_id, decisions, actor, remember=body.remember)


class RecordCorrection(BaseModel):
    field: str
    value: str | None


@router.patch("/projects/{project_id}/records/{record_id}")
def correct_record(project_id: str, record_id: str, body: RecordCorrection, db: Database = Depends(db_dep),
                   actor: str = Depends(actor_dep)) -> dict[str, Any]:
    """Engineer correction of an extraction error. Corrected fields are tracked on the record."""
    require_project(db, project_id)
    rec: FMEARecord | ControlPlanRecord | None = db.get(FMEARecord, record_id) or db.get(ControlPlanRecord, record_id)
    if rec is None or rec.project_id != project_id:
        raise HTTPException(404, "Record not found")
    allowed = FMEA_FIELDS if isinstance(rec, FMEARecord) else CONTROL_PLAN_FIELDS
    if body.field not in allowed:
        raise HTTPException(400, f"Field '{body.field}' cannot be edited")
    value: Any = (body.value or "").strip() or None
    if isinstance(rec, FMEARecord) and body.field in SCORE_FIELDS and value is not None:
        if not value.isdigit():
            raise HTTPException(400, "Scores must be whole numbers")
        value = int(value)
        rec.raw_values.pop(body.field, None)
    old = getattr(rec, body.field)
    setattr(rec, body.field, value)
    if body.field not in rec.corrected_fields:
        rec.corrected_fields.append(body.field)
    db.put(rec)
    record_event(db, project_id, "record.corrected",
                 f"{rec.key}: '{body.field}' corrected", actor=actor, record_id=rec.id, field=body.field,
                 old=str(old) if old is not None else None, new=str(value) if value is not None else None)
    return rec.model_dump(mode="json")
