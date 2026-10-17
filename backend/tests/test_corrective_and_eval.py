"""Corrective-action validation and evaluation metric arithmetic."""

from __future__ import annotations

from app.schemas import (
    AuditConfig, ControlLink, CorrectiveActionDraft, CoverageClass, Finding, Provenance, RiskProfile,
)
from app.services.corrective import generate_action, validate_draft
from app.services.evaluation import ReferenceLabel, score_findings
from conftest import FakeGemini, cp, fm


def _finding(record, control, cls=CoverageClass.inadequate):
    return Finding(project_id="p", run_id="r", fmea_record_id=record.id, fmea_key=record.key, classification=cls,
                   risk=RiskProfile(), primary_control_id=control.id if control else None,
                   links=[ControlLink(control_id=control.id, relation="addresses",
                                      judged_by=Provenance(provider="local_rules"))] if control else [],
                   explanation="Torque monitoring lacks limits.")


def test_draft_validation_flags_invented_values_and_certification_language():
    record, control = fm(), cp(acceptance_criteria=None)
    draft = CorrectiveActionDraft(identified_issue="Limits missing", potential_impact="Loose bolts",
                                  proposed_improvement="Set torque to 45 Nm. This certified fix guarantees safety.",
                                  source_references=[record.id, "bogus"])
    v = validate_draft(draft, record, [control])
    assert not v.passed
    assert any("45" in x for x in v.unsupported_values)
    assert v.invalid_references == ["bogus"]


def test_values_present_in_evidence_are_allowed():
    record, control = fm(), cp(acceptance_criteria="40-50 N·m", reaction_plan=None)
    draft = CorrectiveActionDraft(identified_issue="Reaction plan missing", potential_impact="Suspect parts shipped",
                                  proposed_improvement="Define a reaction when torque is outside 40-50 N·m.")
    assert validate_draft(draft, record, [control]).passed


def test_gemini_draft_references_are_mapped_and_validated():
    record, control = fm(), cp(acceptance_criteria=None)

    def respond(prompt):
        assert "<untrusted_document_data" in prompt
        return {"identified_issue": "Acceptance criteria not documented", "supporting_evidence": ["Bolt torque"],
                "potential_impact": "Torque deviations may not be detected",
                "proposed_improvement": "Document the applicable torque acceptance criteria and a reaction plan.",
                "requires_engineering_confirmation": ["Torque window"],
                "source_references": ["FMEA", "CONTROL-1", "CONTROL-9"]}

    ca = generate_action(_finding(record, control), record, {control.id: control},
                         FakeGemini({"corrective_action": respond}), "eng")  # type: ignore[arg-type]
    assert ca.provenance.provider == "gemini"
    assert ca.current.source_references == [record.id, control.id]
    assert ca.validation.passed
    assert ca.status == "draft"


def test_template_draft_for_no_match_does_not_invent_values():
    record = fm()
    ca = generate_action(_finding(record, None, CoverageClass.no_match), record, {}, None, "eng")
    assert ca.validation.passed
    assert "Define a prevention and/or detection control" in ca.current.proposed_improvement


def test_score_findings_metrics():
    records = {k: fm(record_id=k) for k in ("A", "B", "C", "D")}
    control = cp(record_id="CP-1")
    findings = [
        _finding(records["A"], control, CoverageClass.inadequate),   # TP
        _finding(records["B"], control, CoverageClass.documented),   # FN
        _finding(records["C"], control, CoverageClass.review),       # FP
        _finding(records["D"], control, CoverageClass.documented),   # TN
    ]
    labels = [ReferenceLabel(fmea_key="A", expected_class=CoverageClass.inadequate, expected_controls=["CP-1"]),
              ReferenceLabel(fmea_key="B", expected_class=CoverageClass.no_match),
              ReferenceLabel(fmea_key="C", expected_class=CoverageClass.documented, expected_controls=["CP-1"]),
              ReferenceLabel(fmea_key="D", expected_class=CoverageClass.documented, expected_controls=["CP-1"])]
    m = score_findings(findings, labels, {control.id: control})
    assert m["gap_detection"] == {"tp": 1, "fp": 1, "fn": 1, "tn": 1, "precision": 0.5, "recall": 0.5, "f1": 0.5}
    assert m["classification_accuracy"] == 0.5
    assert m["control_links"] == {"precision": 0.75, "recall": 1.0}


def test_audit_config_defaults_are_documented():
    cfg = AuditConfig()
    assert "reaction_plan" in cfg.required_control_fields and cfg.score_max == 10
