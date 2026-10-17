"""Evaluation against labelled reference data.

Measures, on actual runs (never hard-coded):
* extraction field accuracy vs reference records,
* gap-detection precision / recall / FP / FN (positive = anything other than
  documented coverage),
* exact 4-class classification accuracy and confusion matrix,
* control-link precision / recall,
* processing time and LLM call counts,
for the hybrid system and simpler baselines (keyword matching, LLM-only).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field

from ..llm import GeminiClient, LLMError
from ..schemas import (
    AuditConfig, AuditMode, AuditRun, ControlPlanRecord, CoverageClass, Finding, FMEARecord, Provenance, utcnow,
)
from .auditor import run_audit
from .text import norm

CLASSES = [c.value for c in CoverageClass]


class ReferenceLabel(BaseModel):
    fmea_key: str
    expected_class: CoverageClass
    expected_controls: list[str] = Field(default_factory=list)  # control-plan record_ids
    scenario: str = ""


class ReferenceSet(BaseModel):
    name: str
    label_status: str
    fmea_file: str
    control_plan_file: str
    labels: list[ReferenceLabel]
    extraction_reference: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


def load_reference(path: Path) -> ReferenceSet:
    return ReferenceSet.model_validate_json(path.read_text(encoding="utf-8"))


def extraction_accuracy(records: list[FMEARecord] | list[ControlPlanRecord], reference: list[dict]) -> dict:
    by_key = {r.record_id: r for r in records if r.record_id}
    total = correct = 0
    missing_records = []
    mismatches = []
    for ref in reference:
        rec = by_key.get(ref["record_id"])
        if rec is None:
            missing_records.append(ref["record_id"])
            total += len(ref) - 1
            continue
        for field, expected in ref.items():
            if field == "record_id":
                continue
            total += 1
            got = getattr(rec, field)
            if norm(str(got) if got is not None else "") == norm(str(expected) if expected is not None else ""):
                correct += 1
            else:
                mismatches.append({"record_id": ref["record_id"], "field": field, "expected": expected, "got": got})
    return {
        "field_accuracy": round(correct / total, 4) if total else None,
        "fields_compared": total,
        "record_recall": round((len(reference) - len(missing_records)) / len(reference), 4) if reference else None,
        "missing_records": missing_records,
        "mismatches": mismatches[:50],
    }


def score_findings(findings: list[Finding], labels: list[ReferenceLabel], controls: dict[str, ControlPlanRecord]) -> dict:
    by_key = {f.fmea_key: f for f in findings}
    rows = []
    for lab in labels:
        f = by_key.get(lab.fmea_key)
        predicted = f.classification.value if f else "missing"
        linked = sorted({controls[l.control_id].key for l in (f.links if f else [])
                         if l.relation != "unrelated" and l.control_id in controls})
        rows.append({"fmea_key": lab.fmea_key, "scenario": lab.scenario, "expected": lab.expected_class.value,
                     "predicted": predicted, "expected_controls": sorted(lab.expected_controls),
                     "predicted_controls": linked})
    df = pd.DataFrame(rows)
    exp_pos = df["expected"] != CoverageClass.documented.value
    pred_pos = df["predicted"] != CoverageClass.documented.value
    tp, fp = int((exp_pos & pred_pos).sum()), int((~exp_pos & pred_pos).sum())
    fn, tn = int((exp_pos & ~pred_pos).sum()), int((~exp_pos & ~pred_pos).sum())
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else None
    confusion = pd.crosstab(pd.Categorical(df["expected"], categories=CLASSES),
                            pd.Categorical(df["predicted"], categories=CLASSES + ["missing"]), dropna=False)
    link_tp = sum(len(set(r["expected_controls"]) & set(r["predicted_controls"])) for r in rows)
    link_pred = sum(len(r["predicted_controls"]) for r in rows)
    link_exp = sum(len(r["expected_controls"]) for r in rows)
    return {
        "gap_detection": {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                          "precision": _r(precision), "recall": _r(recall), "f1": _r(f1)},
        "classification_accuracy": _r(float((df["expected"] == df["predicted"]).mean())) if len(df) else None,
        "control_links": {"precision": _r(link_tp / link_pred) if link_pred else None,
                          "recall": _r(link_tp / link_exp) if link_exp else None},
        "confusion_matrix": {"labels": CLASSES, "columns": CLASSES + ["missing"],
                             "matrix": confusion.values.tolist()},
        "per_item": rows,
    }


def _r(x: float | None) -> float | None:
    return round(x, 4) if x is not None else None


def evaluate_modes(project_id: str, fmeas: list[FMEARecord], controls: list[ControlPlanRecord],
                   reference: ReferenceSet, llm: GeminiClient | None,
                   config: AuditConfig | None = None) -> list[dict]:
    """Run each available mode on the same extracted records and score it."""
    config = config or AuditConfig()
    cp_by_id = {c.id: c for c in controls}
    modes: list[tuple[str, AuditMode, GeminiClient | None, str]] = [
        ("Keyword baseline", AuditMode.keyword_baseline, None, "keyword"),
        ("Hybrid (local rules adapter)", AuditMode.hybrid, None, "local_rules"),
    ]
    if llm is not None:
        modes += [("LLM-only (Gemini direct classification)", AuditMode.llm_only, llm, "gemini"),
                  ("Hybrid (Gemini + deterministic rules)", AuditMode.hybrid, llm, "gemini")]
    results = []
    for name, mode, client, provider in modes:
        run = AuditRun(project_id=project_id, fmea_document_id=fmeas[0].document_id if fmeas else "",
                       control_plan_document_id=controls[0].document_id if controls else "", mode=mode,
                       config=config, provenance=Provenance(provider=provider, model=client.model if client else None))
        started = time.perf_counter()
        try:
            findings = run_audit(run, fmeas, controls, client)
        except LLMError as exc:
            results.append({"system": name, "mode": mode.value, "provider": provider, "error": str(exc)})
            continue
        fallbacks = sum(1 for f in findings for l in f.links if l.judged_by.fallback_reason)
        results.append({
            "system": name, "mode": mode.value, "provider": provider, "model": run.provenance.model,
            "duration_ms": int((time.perf_counter() - started) * 1000), "llm_calls": run.llm_calls,
            "fallback_links": fallbacks, **score_findings(findings, reference.labels, cp_by_id),
        })
    return results


def save_report(report: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
    path = out_dir / f"evaluation_{stamp}.json"
    text = json.dumps(report, indent=2, default=str)
    path.write_text(text, encoding="utf-8")
    (out_dir / "latest.json").write_text(text, encoding="utf-8")
    return path
