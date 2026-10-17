"""Automated evaluation of ADK agent runs: output quality, grounding and tool usage.

Output quality reuses the labelled reference sets (coverage class, gap precision / recall). Grounding and
tool-usage metrics are computed from the persisted ``AgentRun.tool_calls``. Nothing is estimated: each number is
derived from stored records of an executed run.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

from ...config import get_settings
from ...db import Database
from ...schemas import AgentRun, AuditRun, ControlPlanRecord, DocumentKind, Finding, Project
from ...security import DOCUMENT_TYPES, validate_upload
from ...storage import LocalStorage
from ..evaluation import load_reference, score_findings
from ..workflow import ingest_document
from .document_workflow import MAX_JUDGE_ROUNDS, run_document_to_findings
from .runtime import agent_model, model_provenance


def tool_usage_metrics(run: AgentRun, n_failure_modes: int) -> dict:
    calls = run.tool_calls
    by_tool: dict[str, dict[str, int]] = {}
    for c in calls:
        t = by_tool.setdefault(c.tool, {"calls": 0, "rejected": 0})
        t["calls"] += 1
        t["rejected"] += int(not c.accepted)
    rel = [c for c in calls if c.tool == "record_relation" and c.accepted]
    rel_verified = sum(1 for c in rel if c.reason == "recorded")
    insp = [c for c in calls if c.tool == "record_inspectability" and c.accepted]
    insp_verified = sum(1 for c in insp if c.reason == "recorded")
    expl = [c for c in calls if c.tool == "submit_explanation"]
    judged = {c.args.get("fmea_record_id") for c in calls if c.tool == "mark_failure_mode_judged" and c.accepted}
    fallback_steps = [s for s in run.steps if "by fallback" in s.detail and "(0 by fallback)" not in s.detail]
    return {
        "tool_calls": len(calls),
        "rejected_calls": sum(not c.accepted for c in calls),
        "rejection_rate": round(sum(not c.accepted for c in calls) / len(calls), 4) if calls else None,
        "by_tool": by_tool,
        "order_violations": sum(1 for c in calls if c.reason == "candidates not retrieved first"),
        "unknown_id_calls": sum(1 for c in calls if "unknown" in c.reason),
        "relation_quote_verification_rate": round(rel_verified / len(rel), 4) if rel else None,
        "inspectability_evidence_rate": round(insp_verified / len(insp), 4) if insp else None,
        "explanations_grounded": sum(1 for c in expl if c.accepted),
        "explanations_rejected": sum(1 for c in expl if not c.accepted),
        "failure_modes_judged_by_agent": len(judged),
        "failure_modes_total": n_failure_modes,
        "agent_coverage": round(len(judged) / n_failure_modes, 4) if n_failure_modes else None,
        "loop_rounds": run.loop_rounds,
        "loop_within_bound": run.loop_rounds <= MAX_JUDGE_ROUNDS,
        "fallback_used": bool(fallback_steps),
        "llm_calls": run.llm_calls,
    }


def evaluate_reference_sets(sets: list[str] | None = None) -> dict:
    """Run Workflow 1 on every labelled reference set in an isolated database and score it."""
    settings = get_settings()
    model = agent_model()
    out = []
    root = settings.evaluation_dir / "reference"
    for ref_path in sorted(root.glob("*/reference.json")):
        if sets and ref_path.parent.name not in sets:
            continue
        reference = load_reference(ref_path)
        tmp = Path(tempfile.mkdtemp(prefix="foundry_agent_eval_"))
        db = Database(tmp / "eval.db")
        storage = LocalStorage(tmp / "storage")
        try:
            project = Project(name=f"agent-eval {reference.name}")
            db.put(project)
            docs = {}
            for kind, fname in ((DocumentKind.fmea, reference.fmea_file),
                                (DocumentKind.control_plan, reference.control_plan_file)):
                up = validate_upload(fname, (ref_path.parent / fname).read_bytes(), allowed=DOCUMENT_TYPES,
                                     max_mb=settings.max_upload_mb)
                docs[kind] = ingest_document(db, storage, None, project.id, kind, up, actor="agent-eval")
            from ...jobs import wait_for

            wait_for(db, [d.job_id for d in docs.values() if d.job_id])
            started = time.perf_counter()
            run = run_document_to_findings(db, storage, project.id, docs[DocumentKind.fmea].id,
                                           docs[DocumentKind.control_plan].id, actor="agent-eval")
            entry = {"set": reference.name, "status": run.status, "provider": run.provider.model_dump(),
                     "duration_ms": int((time.perf_counter() - started) * 1000)}
            if run.status == "completed":
                audit = db.get(AuditRun, run.outputs["audit_run_id"])
                findings = db.list(Finding, parent_id=audit.id)  # type: ignore[union-attr]
                controls = {c.id: c for c in db.list(ControlPlanRecord, parent_id=docs[DocumentKind.control_plan].id)}
                scored = score_findings(findings, reference.labels, controls)
                entry["quality"] = {k: v for k, v in scored.items() if k != "per_item"}
                entry["errors"] = [i for i in scored.get("per_item", []) if i["expected"] != i["predicted"]]
                entry["tool_usage"] = tool_usage_metrics(run, len(findings))
            out.append(entry)
        finally:
            db.close()
            shutil.rmtree(tmp, ignore_errors=True)
    return {"workflow": "document_to_findings", "model": model_provenance(model).model_dump(), "sets": out}
