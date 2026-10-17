"""Deterministic engineering checks.

These rules decide documentation *completeness*. They never call an LLM, so
their behaviour is reproducible and unit-testable. Thresholds and vocabularies
are configurable through :class:`AuditConfig` because organisations use
different risk-ranking schemes.
"""

from __future__ import annotations

from ..schemas import AuditConfig, ControlPlanRecord, FMEARecord, Issue, IssueCode, RiskProfile, SCORE_FIELDS
from .text import contains_phrase, has_measurable_value, step_key, tokens

# Words indicating a defined containment / disposition step in a reaction plan.
CONCRETE_REACTION_WORDS = {
    "quarantine", "segregate", "contain", "containment", "stop", "hold", "scrap", "rework", "sort", "reinspect",
    "re", "recheck", "retighten", "repress", "replace", "recalibrate", "block", "tag", "reject", "isolate",
    "purge", "100", "lock", "red",
}

FIELD_LABELS = {
    "control_method": "control / evaluation method",
    "acceptance_criteria": "specification / acceptance criteria",
    "frequency": "inspection frequency / sample size",
    "reaction_plan": "reaction plan",
    "responsible_role": "responsible role",
    "linked_equipment": "linked equipment",
    "characteristic": "controlled characteristic",
}


def risk_profile(fm: FMEARecord, config: AuditConfig) -> RiskProfile:
    def valid(v: int | None) -> int | None:
        return v if v is not None and config.score_min <= v <= config.score_max else None

    s, o, d = valid(fm.severity), valid(fm.occurrence), valid(fm.detection)
    rpn = s * o * d if None not in (s, o, d) else None
    high, basis = False, ""
    if config.risk_method == "rpn":
        if rpn is not None:
            high = rpn >= config.rpn_high_threshold
            basis = f"RPN {rpn} {'≥' if high else '<'} {config.rpn_high_threshold}"
        else:
            basis = "RPN not computable (missing/invalid S, O or D)"
        if s is not None and s >= config.severity_high_threshold:
            high = True
            basis += f"; severity {s} ≥ {config.severity_high_threshold}"
    elif config.risk_method == "severity":
        high = s is not None and s >= config.severity_high_threshold
        basis = f"Severity {s if s is not None else 'missing'} vs threshold {config.severity_high_threshold}"
    else:
        so = s * o if s is not None and o is not None else None
        high = so is not None and so >= config.so_high_threshold
        basis = f"S×O {so if so is not None else 'not computable'} vs threshold {config.so_high_threshold}"
    return RiskProfile(severity=s, occurrence=o, detection=d, rpn=rpn, high_priority=high, basis=basis.strip("; "))


def validate_fmea(fm: FMEARecord, config: AuditConfig) -> list[Issue]:
    issues: list[Issue] = []
    for field in ("failure_mode", "potential_cause", "process_step"):
        if not getattr(fm, field):
            issues.append(Issue(code=IssueCode.fmea_missing_field, level="warning", field=field, record_id=fm.id,
                                message=f"FMEA record does not document the {field.replace('_', ' ')}."))
    for field in SCORE_FIELDS:
        value, raw = getattr(fm, field), fm.raw_values.get(field)
        if raw is not None:
            issues.append(Issue(code=IssueCode.fmea_invalid_score, level="warning", field=field, record_id=fm.id,
                                message=f"{field.title()} value '{raw}' is not a valid integer score."))
        elif value is None:
            issues.append(Issue(code=IssueCode.fmea_missing_field, level="warning", field=field, record_id=fm.id,
                                message=f"{field.title()} score is not documented."))
        elif not config.score_min <= value <= config.score_max:
            issues.append(Issue(code=IssueCode.fmea_invalid_score, level="warning", field=field, record_id=fm.id,
                                message=f"{field.title()} {value} is outside the configured "
                                        f"{config.score_min}–{config.score_max} scale."))
    if not fm.prevention_controls and not fm.detection_controls:
        issues.append(Issue(code=IssueCode.fmea_no_documented_controls, level="info", record_id=fm.id,
                            message="The FMEA lists no current prevention or detection controls for this failure mode."))
    return issues


def check_control(fm: FMEARecord, cp: ControlPlanRecord, config: AuditConfig) -> list[Issue]:
    """Completeness checks for a control that has been related to a failure mode."""
    issues: list[Issue] = []
    for field in config.required_control_fields:
        if not getattr(cp, field, None):
            issues.append(Issue(code=IssueCode.missing_control_field, level="blocking", field=field, record_id=cp.id,
                                message=f"Control plan item does not document the {FIELD_LABELS.get(field, field)}."))
    if (cp.acceptance_criteria and not has_measurable_value(cp.acceptance_criteria)
            and (phrase := contains_phrase(cp.acceptance_criteria, config.vague_acceptance_phrases))):
        issues.append(Issue(code=IssueCode.vague_acceptance, level="warning", field="acceptance_criteria",
                            record_id=cp.id,
                            message=f"Acceptance criteria '{cp.acceptance_criteria}' are non-specific "
                                    f"(matches '{phrase}'); limits are not established in the document."))
    if (cp.reaction_plan and not (set(tokens(cp.reaction_plan)) & CONCRETE_REACTION_WORDS)
            and (phrase := contains_phrase(cp.reaction_plan, config.vague_reaction_phrases))):
        issues.append(Issue(code=IssueCode.vague_reaction, level="warning", field="reaction_plan", record_id=cp.id,
                            message=f"Reaction plan '{cp.reaction_plan}' does not define containment or disposition "
                                    f"of suspect product (matches '{phrase}')."))
    fs, cs = step_key(fm.process_step), step_key(cp.process_step)
    if fs and cs and fs != cs:
        issues.append(Issue(code=IssueCode.process_step_mismatch, level="warning", field="process_step",
                            record_id=cp.id,
                            message=f"Control is documented at process step '{cp.process_step}' but the failure mode "
                                    f"occurs at '{fm.process_step}'."))
    if fm.component_id and cp.component_id and fm.component_id.strip().lower() != cp.component_id.strip().lower():
        issues.append(Issue(code=IssueCode.component_mismatch, level="warning", field="component_id", record_id=cp.id,
                            message=f"Control references component '{cp.component_id}' but the failure mode concerns "
                                    f"'{fm.component_id}'."))
    return issues
