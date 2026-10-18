"""ADK Workflows 5 (inspection-performance interpretation) and 6 (corrective-action drafting).

W5 performance_feedback
  START → load_feedback ─┬ "llm"   → performance_interpreter (LlmAgent) → finalize_interpretations
                         └ "local" ───────────────────────────────────→ finalize_interpretations
  The agent explains MEASURED numbers it receives from tools; every number it writes must occur in them. It never
  changes FMEA ratings: the engineer reviews the feedback (human gate).

W6 corrective_action
  START → prepare_action ─┬ "llm"   → corrective_action_agent (LlmAgent) → finalize_action
                          └ "local" ───────────────────────────────────→ finalize_action
  A deterministic draft always exists first; the agent may replace it through submit_draft, which validates
  numbers, references and certification language and returns the reasons on rejection (bounded retries).
  The action stays a DRAFT until an engineer approves it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...db import Database
from ...schemas import (
    AgentRun, ControlPlanRecord, CorrectiveAction, CorrectiveActionDraft, DraftValidation, EvaluationRun, Finding,
    FMEARecord, InspectionFeedback, InspectionModel, ReviewEvent, utcnow,
)
from ..corrective import template_draft
from ..matching import cp_full_text, fm_full_text
from ..text import norm, unsupported_values
from ..vision.feedback import draft_from_feedback
from .runtime import (
    SECURITY_INSTRUCTION, Recorder, adk_version, agent_model, load_agent_run, model_provenance, run_workflow,
)

W5, W6 = "performance_feedback", "corrective_action"
MAX_DRAFT_ATTEMPTS = 3
FORBIDDEN = ("certified", "guarantee", "guaranteed", "eliminates all", "no longer occurs")


def _agent(name: str, model, instruction: str, tools: list, rec: Recorder):
    from google.adk.agents import LlmAgent
    from google.adk.tools import FunctionTool
    from google.genai import types

    def count(callback_context, llm_response):
        rec.run.llm_calls += 1
        return None

    return LlmAgent(name=name, model=model, global_instruction=SECURITY_INSTRUCTION, instruction=instruction,
                    tools=[FunctionTool(t) for t in tools], after_model_callback=count,
                    generate_content_config=types.GenerateContentConfig(temperature=0.0))


def _graph(name: str, rec: Recorder, model, nodes: dict[str, Any], agent_factory):
    from google.adk.agents import Context
    from google.adk.workflow import START, Workflow, node

    def fn(n, impl):
        def run_node(ctx: Context):
            return impl(ctx)
        run_node.__name__ = n
        return node(run_node, name=n)

    first, last = fn(*nodes["first"]), fn(*nodes["last"])
    if model is not None:
        agent = agent_factory()
        edges = [(START, first), (first, {"llm": agent, "local": last}), (agent, last)]
    else:
        edges = [(START, first), (first, {"llm": last, "local": last})]
    return Workflow(name=name, edges=edges)


def _execute(db: Database, run: AgentRun, build) -> AgentRun:
    """Run the workflow; on a live-model failure repeat deterministically and record the reason."""
    model = agent_model()
    for attempt in ([model, None] if model is not None else [None]):
        rec = Recorder(db, run)
        try:
            run_workflow(build(attempt, rec), app_name="foundry")
            break
        except Exception as exc:
            msg = f"{type(exc).__name__}: {str(exc)[:300]}"
            rec.step("workflow", kind="agent", detail=msg, status="failed")
            run.error = msg
            if attempt is None:
                rec.finish("failed", error=msg)
                raise
            run.provider = model_provenance(None)
            run.provider.fallback_reason = msg
    return load_agent_run(db, run.id) or run


# ---------------------------------------------------------------------------
# W5 performance interpretation
# ---------------------------------------------------------------------------


INTERPRET_INSTRUCTION = """AGENT: performance_interpreter
Explain, for a quality engineer, what the MEASURED camera-inspection results mean for each FMEA failure mode.
Use only the numbers returned by list_feedback; do not compute new numbers. Mention sample size and
uncertainty. You may suggest that the engineer REVIEW the detection control or detection rating, but never state a
new rating value and never claim the inspection is qualified or certified.
1. Call list_feedback. 2. Call submit_interpretation once per feedback_id (2-4 sentences). 3. Reply DONE."""


def _metrics_text(fb: InspectionFeedback, fm: FMEARecord | None, model: InspectionModel | None) -> str:
    ci = f"{fb.recall_ci[0]:.2f}-{fb.recall_ci[1]:.2f}" if fb.recall_ci else "n/a"
    return (f"failure mode: {fm.failure_mode if fm else fb.fmea_key}; model: {model.name if model else fb.model_id} "
            f"(experimental); real defect test images: {fb.n_real_defects}; detected: {fb.detected}; "
            f"missed: {fb.false_negatives}; recall: {fb.recall:.2f} ({round((fb.recall or 0) * 100)} %); "
            f"95% interval: {ci}; target met: {fb.adequate}; FMEA detection rating D: "
            f"{fm.detection if fm else 'n/a'}; current detection control: {fm.detection_controls if fm else 'n/a'}")


def _template_interpretation(fb: InspectionFeedback) -> str:
    if fb.adequate is None:
        return (f"Only {fb.n_real_defects} real defect examples were available; too few to judge detection performance "
                "for this failure mode. More real examples are needed before drawing conclusions.")
    verdict = "meets" if fb.adequate else "does not meet"
    return (f"The experimental model detected {fb.detected} of {fb.n_real_defects} real defect images "
            f"({fb.false_negatives} missed), which {verdict} the review target. Engineering review of the detection "
            "control and its documented effectiveness is suggested before relying on camera inspection.")


def run_performance_interpretation(db: Database, project_id: str, evaluation_run_id: str, actor: str) -> AgentRun:
    run = AgentRun(project_id=project_id, workflow=W5, created_by=actor, inputs={"evaluation_run_id": evaluation_run_id},
                   provider=model_provenance(agent_model()), adk_version=adk_version())
    db.put(run)
    ev = db.get(EvaluationRun, evaluation_run_id)
    if ev is None or ev.project_id != project_id:
        raise ValueError("Evaluation run not found")

    def build(model, rec: Recorder):
        items: dict[str, tuple[InspectionFeedback, str]] = {}
        done: set[str] = set()

        def load(ctx):
            for fb in db.list(InspectionFeedback, parent_id=evaluation_run_id):
                items[fb.id] = (fb, _metrics_text(fb, db.get(FMEARecord, fb.fmea_record_id),
                                                  db.get(InspectionModel, fb.model_id)))
            ctx.route = "llm" if model is not None and items else "local"
            rec.step("load_feedback", detail=f"{len(items)} feedback record(s)")
            return {"feedback": len(items)}

        def list_feedback() -> dict:
            """Return the measured inspection results per failure mode (numbers computed deterministically)."""
            rec.tool("performance_interpreter", "list_feedback", {}, True, f"{len(items)} records")
            return {"feedback": [{"feedback_id": k, "measured": v[1]} for k, v in items.items()]}

        def submit_interpretation(feedback_id: str, interpretation: str) -> dict:
            """Record a 2-4 sentence interpretation of one feedback record's measured results."""
            args = {"feedback_id": feedback_id, "interpretation": interpretation}
            if feedback_id not in items:
                rec.tool("performance_interpreter", "submit_interpretation", args, False, "unknown feedback")
                return {"accepted": False, "error": "Unknown feedback_id"}
            fb, metrics = items[feedback_id]
            bad = unsupported_values(interpretation, metrics)
            lowered = norm(interpretation)
            if bad or any(w in lowered for w in FORBIDDEN) or not interpretation.strip():
                reason = f"values not in the measurements: {bad}" if bad else "certification / guarantee language"
                rec.tool("performance_interpreter", "submit_interpretation", args, False, reason)
                return {"accepted": False, "error": reason}
            fb.interpretation, fb.interpretation_provenance = interpretation.strip()[:1200], model_provenance(model)
            db.put(fb)
            done.add(feedback_id)
            rec.tool("performance_interpreter", "submit_interpretation", args, True, "grounded",
                     [fb.fmea_record_id, fb.model_id])
            return {"accepted": True}

        def finalize(ctx):
            for k, (fb, _) in items.items():
                if k not in done:
                    fb.interpretation = _template_interpretation(fb)
                    fb.interpretation_provenance = model_provenance(None)
                    if model is not None:
                        fb.interpretation_provenance.fallback_reason = "No grounded agent interpretation"
                    db.put(fb)
            rec.step("finalize_interpretations", kind="gate",
                     detail=f"{len(done)} agent / {len(items) - len(done)} template interpretation(s); "
                            "engineer review of each feedback record required")
            rec.finish("awaiting_review", interpreted=len(items), by_agent=len(done), awaiting="engineer_feedback_review")
            return {"interpreted": len(items)}

        return _graph(W5, rec, model, {"first": ("load_feedback", load), "last": ("finalize_interpretations", finalize)},
                      lambda: _agent("performance_interpreter", model, INTERPRET_INSTRUCTION,
                                     [list_feedback, submit_interpretation], rec))

    return _execute(db, run, build)


# ---------------------------------------------------------------------------
# W6 corrective action
# ---------------------------------------------------------------------------


ACTION_INSTRUCTION = """AGENT: corrective_action_agent
Draft a corrective-action proposal for a quality engineer from the evidence returned by get_action_context.
Propose documentation / inspection-plan improvements only. NEVER state numeric values, limits, frequencies or
ratings unless they appear verbatim in the evidence; list values to be determined in
requires_engineering_confirmation. Cite only the reference ids given. Never claim the action is certified or
will prevent defects. Keep three claims separate: documentation gap, measured inspection performance, physical
control effectiveness (not established).
1. Call get_action_context. 2. Call submit_draft. If it is rejected, fix the listed problems and submit again.
3. Reply DONE."""


@dataclass
class ActionCtx:
    ca: CorrectiveAction
    fm: FMEARecord
    refs: dict[str, str]  # reference label -> record id
    evidence: str
    facts: list[str] = field(default_factory=list)
    attempts: int = 0
    accepted: bool = False


def _validate(draft: CorrectiveActionDraft, actx: ActionCtx) -> DraftValidation:
    text = " ".join([draft.identified_issue, draft.potential_impact, draft.proposed_improvement])
    bad = unsupported_values(text, actx.evidence)
    invalid = [r for r in draft.source_references if r not in actx.refs.values()]
    notes = []
    if bad:
        notes.append("Remove or confirm numeric values not present in the evidence.")
    if invalid:
        notes.append("Cite only the reference ids provided.")
    if any(w in norm(text) for w in FORBIDDEN):
        notes.append("Remove certification / guarantee language.")
    return DraftValidation(passed=not notes, unsupported_values=bad, invalid_references=invalid, notes=notes)


def _prepare_action(db: Database, finding: Finding | None, feedback: InspectionFeedback | None,
                    actor: str) -> ActionCtx:
    if feedback is not None:
        ca = draft_from_feedback(db, feedback, actor)  # deterministic draft, persisted
        fm = db.get(FMEARecord, feedback.fmea_record_id)
        evidence = "\n".join(ca.ai_draft.supporting_evidence + [fm_full_text(fm), fm.source.text])  # type: ignore[arg-type]
        return ActionCtx(ca=ca, fm=fm, refs={"FMEA": fm.id}, evidence=evidence,  # type: ignore[arg-type]
                         facts=[ca.ai_draft.identified_issue])
    assert finding is not None
    fm = db.get(FMEARecord, finding.fmea_record_id)
    cps = [cp for l in finding.links if l.relation != "unrelated" and (cp := db.get(ControlPlanRecord, l.control_id))]
    primary = db.get(ControlPlanRecord, finding.primary_control_id) if finding.primary_control_id else None
    draft = template_draft(finding, fm, primary)  # type: ignore[arg-type]
    refs = {"FMEA": fm.id} | {f"CONTROL-{i + 1}": c.id for i, c in enumerate(cps)}  # type: ignore[union-attr]
    evidence = "\n".join([fm_full_text(fm), fm.source.text] + [cp_full_text(c) + "\n" + c.source.text for c in cps])  # type: ignore[arg-type]
    ca = CorrectiveAction(project_id=finding.project_id, finding_id=finding.id, run_id=finding.run_id,
                          fmea_key=finding.fmea_key, ai_draft=draft, current=draft.model_copy(deep=True),
                          provenance=model_provenance(None), validation=DraftValidation(passed=True),
                          history=[ReviewEvent(action="generated", actor=actor, comment="Deterministic template draft")])
    actx = ActionCtx(ca=ca, fm=fm, refs=refs, evidence=evidence,  # type: ignore[arg-type]
                     facts=[i.message for i in finding.issues if i.level != "info"])
    ca.validation = _validate(draft, actx)
    db.put(ca)
    return actx


def run_corrective_action(db: Database, project_id: str, actor: str, finding: Finding | None = None,
                          feedback: InspectionFeedback | None = None) -> tuple[AgentRun, CorrectiveAction]:
    run = AgentRun(project_id=project_id, workflow=W6, created_by=actor,
                   inputs={"finding_id": finding.id if finding else None,
                           "feedback_id": feedback.id if feedback else None},
                   provider=model_provenance(agent_model()), adk_version=adk_version())
    db.put(run)
    actx = _prepare_action(db, finding, feedback, actor)

    def build(model, rec: Recorder):
        def prepare(ctx):
            ctx.route = "llm" if model is not None else "local"
            rec.step("prepare_action", detail=f"deterministic draft {actx.ca.id} created; route={ctx.route}")
            return {"draft": actx.ca.id}

        def get_action_context() -> dict:
            """Return the evidence, reference ids and the deterministic draft for this corrective action."""
            rec.tool("corrective_action_agent", "get_action_context", {}, True, "", list(actx.refs.values()))
            return {"reference_ids": actx.refs, "identified_gaps": actx.facts, "evidence": actx.evidence[:6000],
                    "deterministic_draft": actx.ca.ai_draft.model_dump(exclude={"source_references"})}

        def submit_draft(identified_issue: str, potential_impact: str, proposed_improvement: str,
                         requires_engineering_confirmation: list[str], supporting_evidence: list[str],
                         source_reference_labels: list[str]) -> dict:
            """Submit the corrective-action draft. source_reference_labels must be labels from reference_ids."""
            actx.attempts += 1
            args = {"identified_issue": identified_issue, "proposed_improvement": proposed_improvement,
                    "source_reference_labels": source_reference_labels, "attempt": actx.attempts}
            if actx.attempts > MAX_DRAFT_ATTEMPTS:
                rec.tool("corrective_action_agent", "submit_draft", args, False, "attempt limit reached")
                return {"accepted": False, "error": "Attempt limit reached; the deterministic draft is kept"}
            draft = CorrectiveActionDraft(
                identified_issue=identified_issue[:800], potential_impact=potential_impact[:800],
                proposed_improvement=proposed_improvement[:1500],
                requires_engineering_confirmation=[x[:200] for x in requires_engineering_confirmation[:10]],
                supporting_evidence=[x[:400] for x in supporting_evidence[:6]],
                source_references=[actx.refs.get(lbl, lbl) for lbl in source_reference_labels])
            validation = _validate(draft, actx)
            if not validation.passed:
                rec.tool("corrective_action_agent", "submit_draft", args, False, "; ".join(validation.notes))
                return {"accepted": False, "problems": validation.notes,
                        "unsupported_values": validation.unsupported_values,
                        "invalid_references": validation.invalid_references}
            ca = actx.ca
            ca.ai_draft, ca.current, ca.validation = draft, draft.model_copy(deep=True), validation
            ca.provenance, ca.updated_at = model_provenance(model), utcnow()
            ca.history.append(ReviewEvent(action="edited", actor="agent:corrective_action_agent",
                                          comment=f"Draft replaced by the ADK agent (attempt {actx.attempts})"))
            db.put(ca)
            actx.accepted = True
            rec.tool("corrective_action_agent", "submit_draft", args, True, "validated", draft.source_references)
            return {"accepted": True}

        def finalize(ctx):
            rec.step("finalize_action", kind="gate",
                     detail=("agent draft accepted" if actx.accepted else "deterministic draft kept")
                            + "; engineer approval required")
            rec.finish("awaiting_review", action_id=actx.ca.id, agent_draft=actx.accepted,
                       awaiting="engineer_action_approval")
            return {"action_id": actx.ca.id}

        return _graph(W6, rec, model, {"first": ("prepare_action", prepare), "last": ("finalize_action", finalize)},
                      lambda: _agent("corrective_action_agent", model, ACTION_INSTRUCTION,
                                     [get_action_context, submit_draft], rec))

    run = _execute(db, run, build)
    return run, db.get(CorrectiveAction, actx.ca.id) or actx.ca
