"""Manufacturing Risk Coverage Auditor.

Pipeline per failure mode (hybrid mode):
  deterministic FMEA validation -> candidate controls -> relation judge
  (Gemini, or local adapter) -> citation verification -> deterministic
  completeness checks -> rule-based classification -> evidence-grounded
  explanation.

The final classification is always computed by deterministic rules from
verifiable facts; model confidence is never used as proof of adequacy.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from pydantic import BaseModel

from ..llm import GeminiClient, LLMError, untrusted
from ..schemas import (
    AuditConfig, AuditMode, AuditRun, ControlLink, ControlPlanRecord, CoverageClass, Finding, FMEARecord, Issue,
    IssueCode, Provenance,
)
from .matching import (
    GeminiJudge, control_features, cp_full_text, fm_full_text, generate_candidates, keyword_judge, local_judge,
)
from .text import unsupported_values
from .validation import check_control, risk_profile, validate_fmea

CLASS_WEIGHT = {
    CoverageClass.no_match: 1.0,
    CoverageClass.inadequate: 0.85,
    CoverageClass.review: 0.6,
    CoverageClass.documented: 0.1,
}


LOCALITY_CODES = {IssueCode.process_step_mismatch, IssueCode.component_mismatch}


def _primary(links_issues: list[tuple[ControlLink, list[Issue]]]) -> tuple[ControlLink, list[Issue]]:
    """Choose the control that governs coverage: a control at the failure mode's own process step / component
    takes precedence; among those, the most completely documented one."""
    return min(
        links_issues,
        key=lambda li: (sum(i.code in LOCALITY_CODES for i in li[1]), sum(i.level == "blocking" for i in li[1]),
                        sum(i.level == "warning" for i in li[1]), -li[0].candidate_score),
    )


def classify(fm: FMEARecord, links: list[ControlLink], controls: dict[str, ControlPlanRecord], config: AuditConfig,
             fmea_issues: list[Issue]) -> tuple[CoverageClass, str | None, list[Issue], list[str]]:
    issues = list(fmea_issues)
    uncertainty: list[str] = []
    for link in links:
        if not link.evidence_verified and link.relation == "addresses":
            # A relation whose citation could not be verified cannot establish coverage.
            link.relation = "partially_addresses"
            issues.append(Issue(code=IssueCode.unverified_citation, level="warning", record_id=link.control_id,
                                message="The semantic match quoted text that could not be found in the source "
                                        "records, so the relation was downgraded to partial."))
            uncertainty.append("A model-cited quote could not be verified against the source document.")

    addressing = [l for l in links if l.relation == "addresses"]
    partial = [l for l in links if l.relation == "partially_addresses"]

    if addressing:
        evaluated = [(l, check_control(fm, controls[l.control_id], config)) for l in addressing]
        primary, control_issues = _primary(evaluated)
        issues.extend(control_issues)
        if any(i.level == "blocking" for i in control_issues):
            cls = CoverageClass.inadequate
        elif any(i.level == "warning" for i in control_issues):
            cls = CoverageClass.review
        else:
            cls = CoverageClass.documented
        primary_id = primary.control_id
    elif partial:
        best = max(partial, key=lambda l: l.candidate_score)
        issues.append(Issue(code=IssueCode.partial_semantic_match, level="warning", record_id=best.control_id,
                            message="Only partially related controls were identified; it is unclear whether the "
                                    "failure mode is covered."))
        issues.extend(check_control(fm, controls[best.control_id], config))
        cls, primary_id = CoverageClass.review, best.control_id
        uncertainty.append("Relationship between the failure mode and the closest control is partial.")
    else:
        issues.append(Issue(code=IssueCode.no_matching_control, level="blocking", record_id=fm.id,
                            message="No control plan item could be related to this failure mode or its cause."))
        cls, primary_id = CoverageClass.no_match, None

    if cls == CoverageClass.documented and (fm.severity or 0) >= config.weak_detection_severity \
            and (fm.detection or 0) >= config.weak_detection_rating:
        cls = CoverageClass.review
        issues.append(Issue(code=IssueCode.weak_detection, level="warning", record_id=fm.id,
                            message=f"Severity {fm.severity} with detection rating {fm.detection}: the FMEA itself "
                                    "documents no effective detection of this failure mode. Confirm that a control "
                                    "verifies it."))
        uncertainty.append("High severity with practically no detection documented in the FMEA.")
    if cls == CoverageClass.documented and any(i.code == IssueCode.fmea_invalid_score for i in fmea_issues):
        cls = CoverageClass.review
        uncertainty.append("FMEA risk scores are invalid, so prioritisation cannot be trusted.")
    if any(i.code == IssueCode.fmea_missing_field and i.field in ("severity", "occurrence", "detection")
           for i in fmea_issues):
        uncertainty.append("Missing FMEA scores: the priority of this finding may be understated.")
    return cls, primary_id, issues, uncertainty


def next_action(cls: CoverageClass, issues: list[Issue]) -> str:
    codes = {i.code for i in issues}
    fields = {i.field for i in issues if i.code == IssueCode.missing_control_field}
    if cls == CoverageClass.no_match:
        return ("Confirm whether a prevention or detection control exists for this failure mode; if not, define one "
                "in the control plan.")
    if cls == CoverageClass.inadequate:
        labels = ", ".join(sorted(f.replace("_", " ") for f in fields if f))
        return f"Review the related control and document the missing information ({labels})."
    if cls == CoverageClass.review:
        if IssueCode.vague_reaction in codes:
            return "Clarify the reaction plan: define containment, disposition of suspect parts and who is responsible."
        if IssueCode.vague_acceptance in codes:
            return "Replace non-specific acceptance wording with the applicable documented limits."
        if IssueCode.weak_detection in codes:
            return "Define a detection control that verifies this failure mode, or confirm the detection rating."
        if IssueCode.process_step_mismatch in codes:
            return "Confirm the control is applied at the process step where the failure mode occurs."
        return "Engineering review: confirm whether the related control covers this failure mode."
    return "No documentation gap identified. Periodic review per normal FMEA maintenance."


def deterministic_explanation(fm: FMEARecord, cls: CoverageClass, primary: ControlPlanRecord | None,
                              issues: list[Issue]) -> str:
    fmname = fm.failure_mode or "This failure mode"
    gap_msgs = [i.message for i in issues if i.level in ("blocking", "warning")]
    if cls == CoverageClass.documented:
        return (f"'{fmname}' is related to control '{primary.characteristic or primary.control_method}' "
                "with method, acceptance criteria, frequency and reaction plan documented.") if primary else ""
    if cls == CoverageClass.no_match:
        return f"No control plan item could be related to '{fmname}'. " + " ".join(gap_msgs[1:])
    ctrl = f"'{primary.characteristic or primary.control_method}'" if primary else "a related control"
    return (f"A potentially relevant control exists ({ctrl}), but the available documentation does not establish "
            f"complete coverage: " + " ".join(gap_msgs) + " Engineering review is recommended.")


class _Explanation(BaseModel):
    explanation: str
    confidence_note: Literal["evidence_sufficient", "evidence_incomplete"]


EXPLAIN_SYSTEM = """Write a concise (2-4 sentences) explanation for a manufacturing quality engineer of why this
finding needs attention, using ONLY the facts provided. Refer to the failure mode and control by name.
Do not introduce numbers, limits or requirements that are not in the facts. Do not claim the process is
unsafe or certified; this is a documentation-coverage assessment."""


def gemini_explanation(llm: GeminiClient, fm: FMEARecord, cls: CoverageClass, primary: ControlPlanRecord | None,
                       issues: list[Issue], links: list[ControlLink]) -> str | None:
    facts = (
        f"Classification: {cls.value}\nDeterministic findings:\n"
        + "\n".join(f"- {i.message}" for i in issues if i.level != "info")
        + "\nRelation rationale: " + "; ".join(l.rationale for l in links if l.relation != "unrelated")
    )
    data = fm_full_text(fm) + ("\n---\n" + cp_full_text(primary) if primary else "")
    result = llm.generate(purpose="explanation", schema=_Explanation, system=EXPLAIN_SYSTEM,
                          prompt=facts + "\n\nRecords:\n" + untrusted("records", data))
    # Grounding check: every number in the explanation must appear in the source facts.
    if unsupported_values(result.explanation, facts + "\n" + data):
        return None
    return result.explanation.strip()


# ---------------------------------------------------------------------------
# LLM-only baseline (used for evaluation comparison)
# ---------------------------------------------------------------------------


class _DirectClassification(BaseModel):
    classification: Literal["documented_coverage", "potentially_inadequate", "no_matching_control", "requires_review"]
    related_candidates: list[str]
    rationale: str


DIRECT_SYSTEM = """Classify how well the control plan covers the FMEA failure mode:
documented_coverage | potentially_inadequate | no_matching_control | requires_review.
List the ids of related control-plan items."""


def llm_only_finding(llm: GeminiClient, run: AuditRun, fm: FMEARecord, controls: list[ControlPlanRecord]) -> Finding:
    ids = {f"C{i + 1}": cp for i, cp in enumerate(controls)}
    blocks = "\n\n".join(f"[{cid}]\n{cp_full_text(cp)}" for cid, cp in ids.items())
    result = llm.generate(purpose="llm_only_classification", schema=_DirectClassification, system=DIRECT_SYSTEM,
                          prompt="FMEA:\n" + untrusted("fmea", fm_full_text(fm))
                          + "\n\nControl plan:\n" + untrusted("control_plan", blocks))
    links = [ControlLink(control_id=ids[c].id, relation="addresses", rationale=result.rationale[:400],
                         judged_by=llm.provenance()) for c in result.related_candidates if c in ids]
    cls = CoverageClass(result.classification)
    risk = risk_profile(fm, run.config)
    return Finding(project_id=run.project_id, run_id=run.id, fmea_record_id=fm.id, fmea_key=fm.key,
                   component_id=fm.component_id, classification=cls, risk=risk, links=links,
                   primary_control_id=links[0].control_id if links else None, explanation=result.rationale,
                   explanation_provenance=llm.provenance(), priority_score=priority(cls, risk, run.config))


def priority(cls: CoverageClass, risk, config: AuditConfig) -> float:
    if config.risk_method == "rpn" and risk.rpn is not None:
        r = risk.rpn / (config.score_max ** 3)
    elif risk.severity is not None:
        r = risk.severity / config.score_max
    else:
        r = 0.5  # unknown risk: mid-priority rather than silently low
    score = CLASS_WEIGHT[cls] * (0.4 + 0.6 * min(r * (3 if config.risk_method == "rpn" else 1), 1.0))
    if risk.high_priority:
        score = min(score * 1.25, 1.0)
    return round(score * 100, 1)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def audit_failure_mode(run: AuditRun, fm: FMEARecord, controls: list[ControlPlanRecord],
                       llm: GeminiClient | None, features: list | None = None) -> Finding:
    config = run.config
    by_id = {cp.id: cp for cp in controls}
    fmea_issues = validate_fmea(fm, config)
    candidates = generate_candidates(fm, controls, config.candidate_top_k, features)
    fallback: str | None = None

    if run.mode == AuditMode.keyword_baseline:
        links = [keyword_judge(fm, cp, s) for cp, s in candidates]
    elif llm is not None:
        try:
            links = GeminiJudge(llm).judge(fm, candidates)
        except LLMError as exc:
            fallback = str(exc)
            links = [local_judge(fm, cp, s, fallback_reason=fallback) for cp, s in candidates]
    else:
        links = [local_judge(fm, cp, s) for cp, s in candidates]

    cls, primary_id, issues, uncertainty = classify(fm, links, by_id, config, fmea_issues)
    if fallback:
        issues.append(Issue(code=IssueCode.judge_unavailable, level="info", record_id=fm.id,
                            message="Gemini was unavailable; relations were judged by the local rules adapter."))
        uncertainty.append("Semantic relations were judged by the local rules adapter, not Gemini.")
    primary = by_id.get(primary_id) if primary_id else None
    risk = risk_profile(fm, config)

    explanation = deterministic_explanation(fm, cls, primary, issues)
    expl_prov = Provenance(provider="deterministic")
    if llm is not None and fallback is None and run.mode == AuditMode.hybrid and cls != CoverageClass.documented:
        try:
            gem = gemini_explanation(llm, fm, cls, primary, issues, links)
            if gem:
                explanation, expl_prov = gem, llm.provenance()
            else:
                uncertainty.append("Gemini explanation rejected by grounding check; deterministic text shown.")
        except LLMError:
            pass
    links.sort(key=lambda l: ({"addresses": 0, "partially_addresses": 1, "unrelated": 2}[l.relation],
                              -l.candidate_score))
    return Finding(
        project_id=run.project_id, run_id=run.id, fmea_record_id=fm.id, fmea_key=fm.key,
        component_id=fm.component_id, classification=cls, risk=risk, links=links, primary_control_id=primary_id,
        issues=issues, explanation=explanation, explanation_provenance=expl_prov, next_action=next_action(cls, issues),
        uncertainty=uncertainty, priority_score=priority(cls, risk, config),
    )


def run_audit(run: AuditRun, fmeas: list[FMEARecord], controls: list[ControlPlanRecord],
              llm: GeminiClient | None) -> list[Finding]:
    started = time.perf_counter()
    calls_before = llm.calls if llm else 0
    if run.mode == AuditMode.llm_only:
        if llm is None:
            raise LLMError("The LLM-only baseline requires Gemini on Vertex AI")
        worker = lambda fm: llm_only_finding(llm, run, fm, controls)  # noqa: E731
    else:
        features = [control_features(cp) for cp in controls]
        worker = lambda fm: audit_failure_mode(run, fm, controls, llm, features)  # noqa: E731
    workers = 1 if llm is None else max(1, llm.settings.llm_max_concurrency)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        findings = list(pool.map(worker, fmeas))
    findings.sort(key=lambda f: f.priority_score, reverse=True)
    run.duration_ms = int((time.perf_counter() - started) * 1000)
    run.llm_calls = (llm.calls - calls_before) if llm else 0
    run.counts = {c.value: sum(f.classification == c for f in findings) for c in CoverageClass}
    run.counts["total"] = len(findings)
    run.status = "completed"
    return findings
