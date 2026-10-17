"""Inspection performance → FMEA / control-plan review.

Measured detection performance on held-out real defects is attached to the failure mode (``InspectionFeedback``).
When it is below the target, Foundry drafts a corrective action for the quality engineer. It never changes the
FMEA detection rating: that requires engineering review under the organisation's FMEA methodology.

Three claims are kept apart (and labelled in every draft):
* documentation gap addressed   — shown by document revalidation;
* inspection model performance  — shown only by a new evaluation on real defects;
* physical control effectiveness — not established by Foundry.
"""

from __future__ import annotations

from fastapi import HTTPException

from ...db import Database
from ...schemas import (
    AuditRun, CorrectiveAction, CorrectiveActionDraft, DraftValidation, EvaluationRun, Finding, FMEARecord,
    InspectionFeedback, InspectionModel, Provenance, ReviewEvent,
)
from ..text import unsupported_values


def _latest_finding(db: Database, project_id: str, fmea_record_id: str) -> Finding | None:
    runs = [r for r in db.list(AuditRun, project_id=project_id) if r.status == "completed"]
    for run in reversed(runs):
        for f in db.list(Finding, parent_id=run.id):
            if f.fmea_record_id == fmea_record_id:
                return f
    return None


def draft_from_feedback(db: Database, fb: InspectionFeedback, actor: str) -> CorrectiveAction:
    fm = db.get(FMEARecord, fb.fmea_record_id)
    model = db.get(InspectionModel, fb.model_id)
    run = db.get(EvaluationRun, fb.evaluation_run_id)
    if fm is None or model is None or run is None:
        raise HTTPException(404, "Feedback references missing records")
    finding = _latest_finding(db, fb.project_id, fb.fmea_record_id)
    if finding is None:
        raise HTTPException(409, "Run a coverage audit first: corrective actions are attached to an audit finding")
    recall_pct = f"{round((fb.recall or 0) * 100)} %"
    measured = (f"Evaluation {run.id}: model '{model.name}' ({model.approach}, experimental) detected {fb.detected} of "
                f"{fb.n_real_defects} held-out real defect images for this failure mode (recall {recall_pct}; "
                f"{fb.false_negatives} missed) at its validation-calibrated threshold.")
    evidence = [fm.source.text[:300], measured]
    if fm.detection_controls:
        evidence.append(f"FMEA current detection control: {fm.detection_controls}"
                        + (f" (D = {fm.detection})" if fm.detection is not None else ""))
    draft = CorrectiveActionDraft(
        identified_issue=(f"Measured camera-inspection performance for '{fm.failure_mode}' is below the review target "
                          f"(recall {recall_pct}, {fb.false_negatives} of {fb.n_real_defects} real defects missed)."),
        supporting_evidence=evidence,
        potential_impact=("If the documented detection controls or detection rating assume reliable visual detection, "
                          "that assumption is not supported by the measured model performance."),
        proposed_improvement=("Quality-engineering review of the detection control for this failure mode: do not rely on "
                              "the experimental inspection model as a detection control; confirm whether the current "
                              "detection rating reflects demonstrated detection effectiveness; consider additional "
                              "detection methods or more representative defect data before re-evaluation."),
        requires_engineering_confirmation=[
            "Detection rating per the organisation's FMEA methodology (not changed by Foundry)",
            "Whether additional real defect examples are required",
            "Any inspection-plan change (method, frequency, reaction plan)",
        ],
        source_references=[fm.id],
    )
    text = " ".join([draft.identified_issue, draft.potential_impact, draft.proposed_improvement])
    unsupported = unsupported_values(text, "\n".join(evidence))
    validation = DraftValidation(passed=not unsupported, unsupported_values=unsupported,
                                 notes=["Claims kept separate: documentation gap / inspection-model performance / "
                                        "physical control effectiveness (not established)."])
    ca = CorrectiveAction(project_id=fb.project_id, finding_id=finding.id, run_id=finding.run_id, fmea_key=fm.key,
                          feedback_id=fb.id,
                          ai_draft=draft, current=draft.model_copy(deep=True),
                          provenance=Provenance(provider="deterministic"), validation=validation,
                          history=[ReviewEvent(action="generated", actor=actor,
                                               comment=f"Drafted from inspection feedback {fb.id}")])
    db.put(ca)
    return ca
