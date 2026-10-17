"""AI Corrective Action Assistant.

Drafts are advisory. Every draft is validated before it is stored:
* any numeric value (torque, tolerance, frequency...) must already appear in the
  source evidence; invented values are flagged and the draft marked failed;
* source references must be ids of records involved in the finding.
Only an engineer can move a draft to ``approved``.
"""

from __future__ import annotations

from pydantic import BaseModel

from ..llm import GeminiClient, LLMError, untrusted
from ..schemas import (
    ControlPlanRecord, CorrectiveAction, CorrectiveActionDraft, CoverageClass, DraftValidation, Finding, FMEARecord,
    Provenance, ReviewEvent,
)
from .matching import cp_full_text, fm_full_text
from .text import norm, unsupported_values
from .validation import FIELD_LABELS


class _Draft(BaseModel):
    identified_issue: str
    supporting_evidence: list[str]
    potential_impact: str
    proposed_improvement: str
    requires_engineering_confirmation: list[str]
    source_references: list[str]


DRAFT_SYSTEM = """Draft a corrective-action proposal for a documentation gap between a Process FMEA and a Control
Plan. The proposal is advisory and will be reviewed by a qualified engineer.
- Propose documentation or inspection-plan improvements only (e.g. "document the applicable acceptance
  criteria", "define an out-of-range reaction procedure").
- NEVER state specific numeric values, limits, torques, tolerances or frequencies unless they appear verbatim in
  the provided records. Put any value that must be determined into requires_engineering_confirmation.
- Never claim the action is certified, verified or will prevent defects.
- supporting_evidence: verbatim excerpts from the records.
- source_references: use only the reference ids given (FMEA / CONTROL)."""


def _evidence_text(fm: FMEARecord, cps: list[ControlPlanRecord]) -> str:
    return "\n".join([fm_full_text(fm), fm.source.text] + [cp_full_text(c) + "\n" + c.source.text for c in cps])


def validate_draft(draft: CorrectiveActionDraft, fm: FMEARecord, cps: list[ControlPlanRecord]) -> DraftValidation:
    text = " ".join([draft.identified_issue, draft.potential_impact, draft.proposed_improvement])
    unsupported = unsupported_values(text, _evidence_text(fm, cps))
    valid_refs = {fm.id} | {c.id for c in cps}
    invalid = [r for r in draft.source_references if r not in valid_refs]
    notes = []
    if unsupported:
        notes.append("Draft contains numeric values not present in the source documents. Remove or confirm them.")
    if invalid:
        notes.append("Draft cited references that are not part of this finding; they were removed.")
    lowered = norm(text)
    if any(w in lowered for w in ("certified", "guarantee", "guaranteed", "eliminates all")):
        notes.append("Draft contains certification/guarantee language, which is not supported by a document review.")
        return DraftValidation(passed=False, unsupported_values=unsupported, invalid_references=invalid, notes=notes)
    return DraftValidation(passed=not unsupported, unsupported_values=unsupported, invalid_references=invalid,
                           notes=notes)


def template_draft(finding: Finding, fm: FMEARecord, primary: ControlPlanRecord | None) -> CorrectiveActionDraft:
    """Deterministic draft used when Gemini is not configured (local development adapter)."""
    missing = [i.field for i in finding.issues if i.code.value == "CONTROL_MISSING_FIELD" and i.field]
    vague = [i.field for i in finding.issues if i.code.value.startswith("CONTROL_VAGUE") and i.field]
    fmname = fm.failure_mode or "the failure mode"
    if finding.classification == CoverageClass.no_match:
        improvement = (f"Define a prevention and/or detection control for '{fmname}' in the control plan, including "
                       "method, acceptance criteria, frequency and reaction plan.")
        confirm = ["Appropriate control method", "Acceptance criteria", "Inspection frequency", "Reaction plan"]
    else:
        name = (primary.characteristic or primary.control_method) if primary else "the related control"
        parts = [f"document the {FIELD_LABELS.get(f, f)}" for f in missing]
        parts += [f"replace the non-specific {FIELD_LABELS.get(f, f)} with explicit content" for f in vague]
        improvement = (f"Review the documented control '{name}' and " + ("; ".join(parts) or
                       "confirm it applies to this failure mode at the correct process step") + ".")
        confirm = [FIELD_LABELS.get(f, f).capitalize() + " values/content" for f in missing + vague] or \
                  ["Applicability of the control to this failure mode"]
    evidence = [fm.source.text[:300]] + ([primary.source.text[:300]] if primary else [])
    return CorrectiveActionDraft(
        identified_issue=finding.explanation[:600],
        supporting_evidence=[e for e in evidence if e],
        potential_impact=(f"If not addressed, '{fmname}' may not be prevented or detected consistently"
                          + (f" (effect documented in FMEA: {fm.failure_effect})." if fm.failure_effect else ".")),
        proposed_improvement=improvement,
        requires_engineering_confirmation=confirm,
        source_references=[fm.id] + ([primary.id] if primary else []),
    )


def generate_action(finding: Finding, fm: FMEARecord, controls: dict[str, ControlPlanRecord],
                    llm: GeminiClient | None, actor: str) -> CorrectiveAction:
    linked = [controls[l.control_id] for l in finding.links if l.relation != "unrelated" and l.control_id in controls]
    primary = controls.get(finding.primary_control_id) if finding.primary_control_id else None
    provenance = Provenance(provider="local_rules")
    draft: CorrectiveActionDraft | None = None
    if llm is not None:
        refs = {"FMEA": fm} | {f"CONTROL-{i + 1}": c for i, c in enumerate(linked)}
        ref_ids = {k: v.id for k, v in refs.items()}
        data = "\n\n".join(f"[{k}]\n" + (fm_full_text(v) if k == "FMEA" else cp_full_text(v))  # type: ignore[arg-type]
                           for k, v in refs.items())
        facts = "\n".join(f"- {i.message}" for i in finding.issues if i.level != "info")
        prompt = (f"Finding classification: {finding.classification.value}\nDetected gaps:\n{facts}\n\n"
                  f"Reference ids you may cite: {list(refs)}\n\nRecords:\n" + untrusted("records", data))
        try:
            out = llm.generate(purpose="corrective_action", prompt=prompt, schema=_Draft, system=DRAFT_SYSTEM,
                               temperature=0.2)
            draft = CorrectiveActionDraft(**out.model_dump(exclude={"source_references"}),
                                          source_references=[ref_ids[r] for r in out.source_references if r in ref_ids]
                                          or [fm.id])
            provenance = llm.provenance()
        except LLMError as exc:
            provenance = Provenance(provider="local_rules", fallback_reason=str(exc))
    if draft is None:
        draft = template_draft(finding, fm, primary)
    validation = validate_draft(draft, fm, linked)
    draft.source_references = [r for r in draft.source_references if r not in validation.invalid_references]
    return CorrectiveAction(
        project_id=finding.project_id, finding_id=finding.id, run_id=finding.run_id, fmea_key=finding.fmea_key,
        ai_draft=draft, current=draft.model_copy(deep=True), provenance=provenance, validation=validation,
        history=[ReviewEvent(action="generated", actor=actor,
                             comment=f"Draft generated by {provenance.provider}"
                                     + (f" ({provenance.model})" if provenance.model else ""))],
    )
