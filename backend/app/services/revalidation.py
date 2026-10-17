"""Corrective-action revalidation: compare a baseline audit with a re-audit on a revised control plan.

This verifies *documentation* improvements only. It does not and cannot verify
physical process effectiveness.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..schemas import (
    CONTROL_PLAN_FIELDS, ControlPlanRecord, CorrectiveAction, CoverageClass, Finding, FMEARecord, Issue,
)

RANK = {CoverageClass.documented: 0, CoverageClass.review: 1, CoverageClass.inadequate: 2, CoverageClass.no_match: 3}
COMPARED_FIELDS = [f for f in CONTROL_PLAN_FIELDS if f != "record_id"]


class RecordChange(BaseModel):
    key: str
    change: Literal["added", "removed", "modified", "unchanged"]
    fields_changed: list[str] = Field(default_factory=list)
    before: dict[str, str | None] | None = None
    after: dict[str, str | None] | None = None


class FindingComparison(BaseModel):
    fmea_key: str
    failure_mode: str | None
    component_id: str | None
    before_finding_id: str | None
    after_finding_id: str | None
    before_class: CoverageClass | None
    after_class: CoverageClass | None
    before_control: dict[str, str | None] | None = None
    after_control: dict[str, str | None] | None = None
    resolved_issues: list[Issue] = Field(default_factory=list)
    remaining_issues: list[Issue] = Field(default_factory=list)
    new_issues: list[Issue] = Field(default_factory=list)
    newly_documented: dict[str, str] = Field(default_factory=dict)
    status: Literal["resolved", "improved", "unchanged", "regressed", "new", "removed"]
    corrective_action_status: str | None = None
    review_status: str | None = None


class RevalidationReport(BaseModel):
    baseline_run_id: str
    run_id: str
    before_counts: dict[str, int]
    after_counts: dict[str, int]
    coverage_before_pct: float
    coverage_after_pct: float
    comparisons: list[FindingComparison]
    record_changes: list[RecordChange]
    disclaimer: str = ("Revalidation compares documentation only. It does not verify the physical effectiveness of "
                       "any manufacturing process or control.")


def _fields(cp: ControlPlanRecord | None) -> dict[str, str | None] | None:
    if cp is None:
        return None
    return {f: getattr(cp, f) for f in ["record_id"] + COMPARED_FIELDS}


def _issue_key(i: Issue) -> tuple[str, str | None]:
    return i.code.value, i.field


def diff_records(before: list[ControlPlanRecord], after: list[ControlPlanRecord]) -> list[RecordChange]:
    b = {cp.key: cp for cp in before}
    a = {cp.key: cp for cp in after}
    changes: list[RecordChange] = []
    for key in list(b) + [k for k in a if k not in b]:
        old, new = b.get(key), a.get(key)
        if old and not new:
            changes.append(RecordChange(key=key, change="removed", before=_fields(old)))
        elif new and not old:
            changes.append(RecordChange(key=key, change="added", after=_fields(new)))
        else:
            changed = [f for f in COMPARED_FIELDS if (getattr(old, f) or "") != (getattr(new, f) or "")]
            changes.append(RecordChange(key=key, change="modified" if changed else "unchanged",
                                        fields_changed=changed, before=_fields(old), after=_fields(new)))
    return changes


def _coverage(findings: list[Finding]) -> float:
    return round(100 * sum(f.classification == CoverageClass.documented for f in findings) / len(findings), 1) \
        if findings else 0.0


def compare_runs(baseline_run_id: str, run_id: str, before: list[Finding], after: list[Finding],
                 fmeas: dict[str, FMEARecord], cps_before: list[ControlPlanRecord], cps_after: list[ControlPlanRecord],
                 actions: list[CorrectiveAction]) -> RevalidationReport:
    cpb = {c.id: c for c in cps_before}
    cpa = {c.id: c for c in cps_after}
    b_by = {f.fmea_key: f for f in before}
    a_by = {f.fmea_key: f for f in after}
    ca_by = {}
    for ca in actions:
        ca_by.setdefault(ca.fmea_key, ca)  # first (oldest) action per failure mode
        if ca.status == "approved":
            ca_by[ca.fmea_key] = ca
    comparisons: list[FindingComparison] = []
    for key in list(b_by) + [k for k in a_by if k not in b_by]:
        fb, fa = b_by.get(key), a_by.get(key)
        ref = fa or fb
        fm = fmeas.get(ref.fmea_record_id)  # type: ignore[union-attr]
        b_issues = [i for i in (fb.issues if fb else []) if i.level != "info"]
        a_issues = [i for i in (fa.issues if fa else []) if i.level != "info"]
        a_keys = {_issue_key(i) for i in a_issues}
        b_keys = {_issue_key(i) for i in b_issues}
        resolved = [i for i in b_issues if _issue_key(i) not in a_keys]
        remaining = [i for i in a_issues if _issue_key(i) in b_keys]
        new = [i for i in a_issues if _issue_key(i) not in b_keys]
        bc = cpb.get(fb.primary_control_id) if fb and fb.primary_control_id else None
        ac = cpa.get(fa.primary_control_id) if fa and fa.primary_control_id else None
        newly: dict[str, str] = {}
        if ac is not None:
            for f in COMPARED_FIELDS:
                if getattr(ac, f) and (bc is None or not getattr(bc, f) or getattr(bc, f) != getattr(ac, f)):
                    if any(i.field == f for i in resolved) or bc is None:
                        newly[f] = getattr(ac, f)
        if fb is None:
            status = "new"
        elif fa is None:
            status = "removed"
        elif fa.classification == CoverageClass.documented and fb.classification != CoverageClass.documented:
            status = "resolved"
        elif RANK[fa.classification] < RANK[fb.classification] or (
                RANK[fa.classification] == RANK[fb.classification] and resolved and not new):
            status = "improved"
        elif RANK[fa.classification] > RANK[fb.classification] or new:
            status = "regressed"
        else:
            status = "unchanged"
        ca = ca_by.get(key)
        comparisons.append(FindingComparison(
            fmea_key=key, failure_mode=fm.failure_mode if fm else None, component_id=ref.component_id,  # type: ignore[union-attr]
            before_finding_id=fb.id if fb else None, after_finding_id=fa.id if fa else None,
            before_class=fb.classification if fb else None, after_class=fa.classification if fa else None,
            before_control=_fields(bc), after_control=_fields(ac), resolved_issues=resolved,
            remaining_issues=remaining, new_issues=new, newly_documented=newly, status=status,
            corrective_action_status=ca.status if ca else None, review_status=fa.review_status if fa else None,
        ))
    order = {"resolved": 0, "improved": 1, "regressed": 2, "unchanged": 3, "new": 4, "removed": 5}
    comparisons.sort(key=lambda c: order[c.status])
    count = lambda fs: {c.value: sum(f.classification == c for f in fs) for c in CoverageClass}  # noqa: E731
    return RevalidationReport(
        baseline_run_id=baseline_run_id, run_id=run_id, before_counts=count(before), after_counts=count(after),
        coverage_before_pct=_coverage(before), coverage_after_pct=_coverage(after), comparisons=comparisons,
        record_changes=diff_records(cps_before, cps_after),
    )
