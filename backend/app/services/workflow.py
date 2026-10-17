"""Application workflows shared by the API, CLI scripts and tests."""

from __future__ import annotations

import logging

from fastapi import HTTPException

from ..db import Database
from ..jobs import JobContext, get_runner
from ..llm import GeminiClient, LLMError
from ..schemas import (
    AuditConfig, AuditEvent, AuditMode, AuditRun, ColumnMapping, ControlPlanRecord, CorrectiveAction, Document,
    DocumentKind, Finding, FMEARecord, Job, MappingMemory, Project, Provenance, ReviewEvent, VisualAssessment,
)
from ..security import ValidatedUpload
from ..storage import Storage
from .auditor import run_audit
from .extraction import extract_document, schema_fields
from .parsing import ParseError
from .revalidation import RevalidationReport, compare_runs
from .text import norm
from .visual import assess_records

log = logging.getLogger("foundry.workflow")


def record_event(db: Database, project_id: str, type_: str, message: str, actor: str = "system", **data) -> None:
    db.put(AuditEvent(project_id=project_id, type=type_, message=message, actor=actor, data=data))


def require_project(db: Database, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


def require_document(db: Database, project_id: str, document_id: str) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or doc.project_id != project_id:
        raise HTTPException(404, "Document not found")
    return doc


def records_for(db: Database, doc: Document) -> list[FMEARecord] | list[ControlPlanRecord]:
    model = FMEARecord if doc.kind == DocumentKind.fmea else ControlPlanRecord
    return db.list(model, parent_id=doc.id)  # type: ignore[return-value]


def _file_type(doc: Document) -> str:
    return "pdf" if doc.filename.lower().endswith(".pdf") else "xlsx"


def _source_key(rec: FMEARecord | ControlPlanRecord) -> tuple:
    s = rec.source
    return (s.sheet, s.page, s.table_index, s.row, s.text if s.row is None else None)


def project_memory(db: Database, project_id: str, kind: DocumentKind) -> dict[str, str | None]:
    return {m.header_norm: m.field for m in db.list(MappingMemory, project_id=project_id) if m.kind == kind.value}


# ---------------------------------------------------------------------------
# Document processing
# ---------------------------------------------------------------------------


def process_document(db: Database, storage: Storage, llm: GeminiClient | None, document_id: str,
                     overrides: list[ColumnMapping] | None = None, ctx: JobContext | None = None,
                     actor: str = "system", agent_proposals=None, agent_provenance: Provenance | None = None,
                     assess: bool = True) -> Document:
    """Parse, interpret columns, extract records and assess visual inspectability for a stored document.

    Re-running it (e.g. after an engineer corrected the column mapping) keeps the ids of records that come
    from the same source location, so audits, assessments and links stay attached, and it preserves values
    an engineer corrected by hand.
    """
    def stage(text: str, progress: float) -> None:
        if ctx:
            ctx.update(stage=text, progress=progress)

    doc = db.get(Document, document_id)
    if doc is None:
        raise ValueError("Document not found")
    stage("Reading stored file", 0.05)
    data = storage.load(doc.storage_uri)
    stage("Parsing tables and interpreting columns", 0.2)
    try:
        records, summary, cols = extract_document(doc, data, _file_type(doc), llm,
                                                  project_memory(db, doc.project_id, doc.kind), overrides,
                                                  agent_proposals, agent_provenance)
    except ParseError as exc:
        doc.status, doc.error = "failed", str(exc)
        db.put(doc)
        record_event(db, doc.project_id, "document.failed", f"'{doc.filename}' could not be parsed: {exc}",
                     actor=actor, document_id=doc.id)
        return doc

    stage("Linking records to previous extraction", 0.6)
    model = FMEARecord if doc.kind == DocumentKind.fmea else ControlPlanRecord
    previous = {_source_key(r): r for r in records_for(db, doc)}
    for rec in records:
        prev = previous.pop(_source_key(rec), None)
        if prev is None:
            continue
        rec.id = prev.id
        for field in prev.corrected_fields:
            setattr(rec, field, getattr(prev, field))
        rec.corrected_fields = list(prev.corrected_fields)
    for stale in previous.values():
        db.delete(model, stale.id)

    doc.extraction, doc.schema_mapping, doc.error = summary, cols, None
    if not records:
        doc.status = "mapping_review" if summary.needs_review else "failed"
        doc.error = "No records could be extracted. " + "; ".join((summary.review_reasons + summary.warnings)[:3])
    else:
        doc.status = "mapping_review" if summary.needs_review else "extracted"
    db.put(doc)
    db.put_many(records)

    if doc.kind == DocumentKind.fmea and assess:
        stage("Assessing visual inspectability of failure modes", 0.75)
        existing = {a.fmea_record_id: a for a in db.list(VisualAssessment, parent_id=doc.id)}
        reviewed = {k for k, a in existing.items() if a.status != "proposed"}
        fresh = assess_records([r for r in records if r.id not in reviewed], llm)  # type: ignore[arg-type]
        for a in fresh:
            old = existing.get(a.fmea_record_id)
            if old is not None:
                a.id = old.id
        keep = {r.id for r in records}
        for k, a in existing.items():
            if k not in keep:
                db.delete(VisualAssessment, a.id)
        db.put_many(fresh)

    record_event(db, doc.project_id, "document.extracted",
                 f"'{doc.filename}': {len(records)} records extracted"
                 + (f"; column mapping needs review ({len(summary.review_reasons)} issue(s))"
                    if summary.needs_review else ""),
                 actor=actor, document_id=doc.id, status=doc.status)
    stage("Done", 1.0)
    return doc


def ingest_document(db: Database, storage: Storage, llm: GeminiClient | None, project_id: str, kind: DocumentKind,
                    upload: ValidatedUpload, revision_of: str | None = None, actor: str = "engineer") -> Document:
    """Store an uploaded file and start its processing job. Returns the document in its current state."""
    revision = 1
    if revision_of:
        previous = require_document(db, project_id, revision_of)
        if previous.kind != kind:
            raise HTTPException(400, "A revision must be the same document kind as the original")
        revision = previous.revision + 1
    doc = Document(project_id=project_id, kind=kind, filename=upload.filename, content_type=upload.content_type,
                   size_bytes=len(upload.data), sha256=upload.sha256, storage_uri="", revision=revision,
                   revision_of=revision_of, status="processing")
    doc.storage_uri = storage.save(f"projects/{project_id}/documents/{doc.id}/{upload.filename}", upload.data,
                                   upload.content_type)
    job = Job(project_id=project_id, type="document.extract", subject_id=doc.id, created_by=actor, stage="Queued")
    doc.job_id = job.id
    db.put(doc)
    record_event(db, project_id, "document.uploaded",
                 f"{'Revision ' + str(revision) + ' of ' if revision_of else ''}{kind.value.replace('_', ' ')} "
                 f"'{doc.filename}' uploaded; processing started", actor=actor, document_id=doc.id, job_id=job.id)

    def run(ctx: JobContext):
        # Deterministic processing only (rules, template memory, keyword assessment). Gemini interpretation of
        # unresolved columns and inspectability is done by the ADK agents of workflow document_to_findings.
        result = process_document(db, storage, None, doc.id, ctx=ctx, actor=actor)
        return {"document_status": result.status, "records": result.extraction.record_count if result.extraction else 0}

    def guarded(ctx: JobContext):
        try:
            return run(ctx)
        except Exception:
            failed = db.get(Document, doc.id)
            if failed is not None and failed.status == "processing":
                failed.status, failed.error = "failed", "Processing failed unexpectedly"
                db.put(failed)
            raise

    get_runner().submit(db, job, guarded)
    return db.get(Document, doc.id) or doc


def confirm_mapping(db: Database, storage: Storage, llm: GeminiClient | None, project_id: str, document_id: str,
                    decisions: dict[tuple[str, int], str | None], actor: str, remember: bool = True) -> Document:
    """Engineer review of a document's column mapping, followed by re-extraction from the stored file.

    ``decisions`` maps (table, column) to a schema field or None (ignore). Columns without a decision keep
    their current applied interpretation; columns still awaiting review without a decision are ignored.
    """
    doc = require_document(db, project_id, document_id)
    if doc.status == "processing":
        raise HTTPException(409, "The document is still being processed")
    if not doc.schema_mapping:
        raise HTTPException(400, "This document has no table column mapping to review")
    allowed = set(schema_fields(doc.kind))
    known = {(c.table, c.column) for c in doc.schema_mapping}
    for key, field in decisions.items():
        if key not in known:
            raise HTTPException(400, f"Unknown column {key[1]} in table {key[0]}")
        if field is not None and field not in allowed:
            raise HTTPException(400, f"'{field}' is not a {doc.kind.value.replace('_', ' ')} field")
    overrides: list[ColumnMapping] = []
    for c in doc.schema_mapping:
        key = (c.table, c.column)
        if key in decisions:
            field, reason = decisions[key], "Set by engineer"
        elif c.status in ("accepted", "confirmed"):
            field, reason = c.field, f"Proposal ({c.method}) confirmed by engineer"
        else:
            field, reason = None, "Not mapped by engineer"
        overrides.append(c.model_copy(update={"field": field, "method": "engineer", "reason": reason}))
    if remember:
        existing = {(m.kind, m.header_norm): m for m in db.list(MappingMemory, project_id=project_id)}
        for o in overrides:
            if not o.header:
                continue
            key = (doc.kind.value, norm(o.header))
            mem = existing.get(key) or MappingMemory(project_id=project_id, kind=doc.kind.value,
                                                     header_norm=key[1], field=None, confirmed_by=actor)
            mem.field, mem.confirmed_by = o.field, actor
            db.put(mem)
    doc.mapping_confirmed_by = actor
    doc.status = "processing"
    job = Job(project_id=project_id, type="document.reextract", subject_id=doc.id, created_by=actor, stage="Queued")
    doc.job_id = job.id
    db.put(doc)
    record_event(db, project_id, "document.mapping_confirmed",
                 f"'{doc.filename}': column mapping reviewed ({len(decisions)} change(s)); re-extracting",
                 actor=actor, document_id=doc.id)
    get_runner().submit(db, job, lambda ctx: {"document_status": process_document(
        db, storage, None, doc.id, overrides=overrides, ctx=ctx, actor=actor).status})
    return db.get(Document, doc.id) or doc


# ---------------------------------------------------------------------------
# Audits
# ---------------------------------------------------------------------------


def execute_audit(db: Database, llm: GeminiClient | None, project_id: str, fmea_doc_id: str, cp_doc_id: str,
                  mode: AuditMode = AuditMode.hybrid, config: AuditConfig | None = None,
                  baseline_run_id: str | None = None, actor: str = "engineer") -> tuple[AuditRun, list[Finding]]:
    fmea_doc = require_document(db, project_id, fmea_doc_id)
    cp_doc = require_document(db, project_id, cp_doc_id)
    if fmea_doc.kind != DocumentKind.fmea or cp_doc.kind != DocumentKind.control_plan:
        raise HTTPException(400, "Select one FMEA and one control plan document")
    if "processing" in (fmea_doc.status, cp_doc.status):
        raise HTTPException(409, "A selected document is still being processed")
    fmeas: list[FMEARecord] = records_for(db, fmea_doc)  # type: ignore[assignment]
    cps: list[ControlPlanRecord] = records_for(db, cp_doc)  # type: ignore[assignment]
    if not fmeas or not cps:
        raise HTTPException(400, "Both documents need extracted records before an audit can run")
    provenance = llm.provenance() if llm is not None and mode != AuditMode.keyword_baseline else \
        Provenance(provider="keyword" if mode == AuditMode.keyword_baseline else "local_rules")
    run = AuditRun(project_id=project_id, fmea_document_id=fmea_doc_id, control_plan_document_id=cp_doc_id,
                   mode=mode, config=config or AuditConfig(), provenance=provenance, baseline_run_id=baseline_run_id)
    for d in (fmea_doc, cp_doc):
        if d.status == "mapping_review":
            run.warnings.append(f"'{d.filename}': column mapping has not been reviewed; some columns may not "
                                "have been extracted")
    try:
        findings = run_audit(run, fmeas, cps, llm)
    except LLMError as exc:
        run.status, run.error = "failed", str(exc)
        db.put(run)
        raise HTTPException(503, str(exc)) from exc
    db.put(run)
    db.put_many(findings)
    record_event(db, project_id, "audit.completed",
                 f"{'Revalidation' if baseline_run_id else 'Audit'} run completed: {run.counts.get('total', 0)} "
                 f"failure modes, {run.counts.get('documented_coverage', 0)} with documented coverage",
                 actor=actor, run_id=run.id, provider=provenance.provider)
    return run, findings


def storage_for_revalidation() -> Storage:
    from ..storage import get_storage

    return get_storage()


def revalidate(db: Database, llm: GeminiClient | None, project_id: str, baseline_run_id: str,
               revised_cp_doc_id: str, actor: str = "engineer") -> tuple[AuditRun, RevalidationReport]:
    baseline = db.get(AuditRun, baseline_run_id)
    if baseline is None or baseline.project_id != project_id:
        raise HTTPException(404, "Baseline run not found")
    if baseline.mode == AuditMode.hybrid:
        # Same pipeline as the baseline: ADK Workflow 1 on the revised control plan, linked to the baseline.
        from .agents.document_workflow import run_document_to_findings

        agent_run = run_document_to_findings(db, storage_for_revalidation(), project_id, baseline.fmea_document_id,
                                             revised_cp_doc_id, actor=actor, config=baseline.config,
                                             baseline_run_id=baseline.id)
        if agent_run.status != "completed":
            raise HTTPException(409, "The revised control plan needs column-mapping review before revalidation")
        run = db.get(AuditRun, agent_run.outputs["audit_run_id"])
        after = None
    else:
        run, after = execute_audit(db, llm, project_id, baseline.fmea_document_id, revised_cp_doc_id, baseline.mode,
                                   baseline.config, baseline_run_id=baseline.id, actor=actor)
    report = build_revalidation_report(db, baseline, run, after)
    for ca in db.list(CorrectiveAction, project_id=project_id):
        if ca.run_id == baseline.id:
            cmp = next((c for c in report.comparisons if c.fmea_key == ca.fmea_key), None)
            if cmp:
                ca.history.append(ReviewEvent(action="revalidated", actor="system",
                                              comment=f"Revalidation: {cmp.status} "
                                                      f"({cmp.before_class.value if cmp.before_class else '-'} → "
                                                      f"{cmp.after_class.value if cmp.after_class else '-'})"))
                db.put(ca)
    record_event(db, project_id, "revalidation.completed",
                 f"Revalidation: documented coverage {report.coverage_before_pct}% → {report.coverage_after_pct}%",
                 actor=actor, run_id=run.id, baseline_run_id=baseline.id)
    return run, report


def build_revalidation_report(db: Database, baseline: AuditRun, run: AuditRun,
                              after: list[Finding] | None = None) -> RevalidationReport:
    before = db.list(Finding, parent_id=baseline.id)
    after = after if after is not None else db.list(Finding, parent_id=run.id)
    fmeas = {f.id: f for f in db.list(FMEARecord, parent_id=baseline.fmea_document_id)}
    cps_before = db.list(ControlPlanRecord, parent_id=baseline.control_plan_document_id)
    cps_after = db.list(ControlPlanRecord, parent_id=run.control_plan_document_id)
    actions = db.list(CorrectiveAction, project_id=baseline.project_id)
    return compare_runs(baseline.id, run.id, before, after, fmeas, cps_before, cps_after, actions)
