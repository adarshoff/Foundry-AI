"""Visual inspectability assessment: which failure modes can plausibly be inspected by a camera?

This links Engine A (documents) to Engine B (visual inspection). For each extracted failure mode it proposes:
* ``camera_inspectable`` yes / no / uncertain,
* a ``defect_category`` from the generic taxonomy (``schemas.DEFECT_CATEGORIES``),
* ``location_text``: a verbatim span from the record that says where the defect occurs.

The assessment is a *proposal*. It is never treated as approved until an engineer reviews it, and it never
asserts that a defect is detectable in practice (that is measured later by model evaluation).

Gemini is used when available (batched, schema-constrained, quotes verified against the record). The local
keyword adapter is the visible fallback.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

from ..llm import GeminiClient, LLMError, untrusted
from ..schemas import DEFECT_CATEGORIES, FMEARecord, Provenance, VisualAssessment
from .text import quote_in, tokens

# Keywords indicating a visible surface defect, per generic category. Matched on the failure mode text (and the
# document's own defect-type column when present) — never on causes, which describe mechanisms, not appearance.
CATEGORY_KEYWORDS: dict[str, set[str]] = {
    "crack": {"crack", "cracks", "cracked", "cracking", "fracture", "fractured", "split", "broken", "break"},
    "scratch": {"scratch", "scratches", "scratched", "scuff", "scuffed", "gouge", "abrasion", "abraded"},
    "discoloration": {"burn", "burns", "burnt", "burned", "scorch", "scorched", "discoloration", "discolouration",
                      "discolored", "discoloured", "stain", "stains", "yellowing", "streak", "streaks", "colour",
                      "color", "dieseling"},
    "deformation": {"deformation", "deformed", "deform", "warp", "warped", "warpage", "sink", "dent", "dented",
                    "distortion", "distorted", "bent", "bend", "shrinkage", "bulge", "squeezed", "crushed",
                    "squashed", "poke", "indentation"},
    "contamination": {"contamination", "contaminated", "debris", "particle", "particles", "foreign", "dirt",
                      "inclusion", "inclusions", "specks", "spots", "spot"},
    "missing_material": {"short", "incomplete", "unfilled", "underfill", "chip", "chipped", "hole", "holes",
                         "void", "voids"},
    "excess_material": {"flash", "burr", "burrs", "excess", "overflow", "vestige"},
    "marking": {"imprint", "print", "printing", "printed", "marking", "illegible", "smeared", "smudged", "legend"},
    "misassembly": {"missing", "misaligned", "misplaced", "reversed", "inverted", "unseated", "absent"},
}
# Properties a 2-D camera image of the surface cannot establish.
NON_VISUAL = {"torque", "force", "pressure", "leak", "leakage", "electrical", "signal", "voltage", "current",
              "speed", "rpm", "noise", "vibration", "weight", "internal", "hardness", "strength", "tensile",
              "preload", "moisture", "viscosity", "conductivity", "resistance", "calibration", "software"}
SURFACE_CATEGORIES = {"crack", "scratch", "discoloration", "deformation", "contamination", "missing_material",
                      "excess_material", "marking"}
_LOCATION = re.compile(
    r"\b(?:near|at|on|around|along|inside|adjacent to|close to|in the|in)\s+(?:the\s+)?([^,;.()]{3,80})", re.I)


def _record_text(fm: FMEARecord) -> str:
    return " ".join(x for x in (fm.failure_mode, fm.defect_type, fm.defect_location, fm.potential_cause,
                                fm.failure_effect, fm.source.text) if x)


def local_assessment(fm: FMEARecord, fallback_reason: str | None = None) -> VisualAssessment:
    text = " ".join(x for x in (fm.failure_mode, fm.defect_type) if x)
    words = set(tokens(text))
    hits = {cat: words & kws for cat, kws in CATEGORY_KEYWORDS.items() if words & kws}
    non_visual = words & NON_VISUAL
    # Prefer the most specific surface category (more keyword hits, then taxonomy order).
    category = max(hits, key=lambda c: (len(hits[c]), -DEFECT_CATEGORIES.index(c))) if hits else None
    if category in SURFACE_CATEGORIES and not non_visual:
        verdict: Literal["yes", "no", "uncertain"] = "yes"
        basis = f"Failure mode describes a visible surface defect ({', '.join(sorted(hits[category]))})."
    elif category and non_visual:
        verdict = "uncertain"
        basis = (f"Visible-defect terms ({', '.join(sorted(hits[category]))}) but also properties a camera "
                 f"cannot measure ({', '.join(sorted(non_visual))}).")
    elif category == "misassembly":
        verdict = "uncertain"
        basis = "Assembly condition; camera inspection depends on whether the feature is visible from the camera."
    elif non_visual:
        verdict, category = "no", None
        basis = f"Failure mode concerns properties a surface image cannot establish ({', '.join(sorted(non_visual))})."
    else:
        verdict = "uncertain"
        basis = "No visual-defect terminology identified; engineering judgement required."
    location = fm.defect_location
    if not location:
        for field in (fm.failure_mode, fm.potential_cause):
            m = _LOCATION.search(field or "")
            if m:
                location = m.group(0).strip()
                break
    return VisualAssessment(
        project_id=fm.project_id, document_id=fm.document_id, fmea_record_id=fm.id, fmea_key=fm.key,
        camera_inspectable=verdict, defect_category=category, location_text=location, basis=basis,
        evidence_quote=fm.failure_mode or "", evidence_verified=bool(fm.failure_mode),
        provenance=Provenance(provider="local_rules", fallback_reason=fallback_reason),
    )


class _Assessment(BaseModel):
    id: str
    camera_inspectable: Literal["yes", "no", "uncertain"]
    defect_category: Literal[
        "crack", "scratch", "discoloration", "deformation", "contamination", "missing_material",
        "excess_material", "marking", "misassembly", "other", "none"]
    location_quote: str
    evidence_quote: str
    basis: str


class _AssessmentResult(BaseModel):
    assessments: list[_Assessment]


ASSESS_SYSTEM = """For each FMEA failure mode decide whether it could plausibly be inspected by a camera looking
at the finished part surface (2-D image). Rules:
- "yes" only when the failure mode itself is a visible surface condition (crack, scratch, burn mark,
  deformation, contamination, missing or excess material).
- "no" when it concerns properties an image cannot show (torque, force, leak, electrical function, internal
  structure, weight).
- "uncertain" otherwise (e.g. assembly conditions whose visibility depends on the camera position).
- defect_category: the closest category, or "none".
- location_quote: a verbatim span from the record that states WHERE the defect occurs, or "" if not stated.
  Never infer a location that is not written.
- evidence_quote: a verbatim span from the record supporting your decision.
You are not deciding whether a model will detect it; that is measured separately."""


def gemini_assessments(llm: GeminiClient, records: list[FMEARecord]) -> list[VisualAssessment]:
    out: list[VisualAssessment] = []
    for start in range(0, len(records), 15):
        chunk = records[start:start + 15]
        ids = {f"F{i + 1}": fm for i, fm in enumerate(chunk)}
        blocks = "\n\n".join(
            f"[{k}]\nFailure mode: {fm.failure_mode}\nDefect type: {fm.defect_type}\nLocation: {fm.defect_location}"
            f"\nCause: {fm.potential_cause}\nEffect: {fm.failure_effect}\nComponent: {fm.component_id}"
            f"\nProcess step: {fm.process_step}" for k, fm in ids.items())
        result = llm.generate(purpose="visual_assessment", schema=_AssessmentResult, system=ASSESS_SYSTEM,
                              prompt="Failure modes:\n" + untrusted("fmea", blocks)
                              + f"\n\nReturn one assessment per id ({', '.join(ids)}).")
        seen: set[str] = set()
        for a in result.assessments:
            if a.id not in ids or a.id in seen:
                continue
            seen.add(a.id)
            fm = ids[a.id]
            source = _record_text(fm)
            verified = quote_in(a.evidence_quote, source)
            location = a.location_quote if a.location_quote and quote_in(a.location_quote, source) else None
            verdict = a.camera_inspectable if verified else "uncertain"
            basis = a.basis[:500] + ("" if verified else " [Evidence quote not found in the record; downgraded.]")
            out.append(VisualAssessment(
                project_id=fm.project_id, document_id=fm.document_id, fmea_record_id=fm.id, fmea_key=fm.key,
                camera_inspectable=verdict, defect_category=None if a.defect_category == "none" else a.defect_category,
                location_text=location or fm.defect_location, basis=basis, evidence_quote=a.evidence_quote[:300],
                evidence_verified=verified, provenance=llm.provenance(),
            ))
        for k, fm in ids.items():
            if k not in seen:
                out.append(local_assessment(fm, fallback_reason="Gemini returned no assessment for this record"))
    return out


def assess_records(records: list[FMEARecord], llm: GeminiClient | None) -> list[VisualAssessment]:
    if not records:
        return []
    if llm is not None:
        try:
            return gemini_assessments(llm, records)
        except LLMError as exc:
            return [local_assessment(fm, fallback_reason=str(exc)) for fm in records]
    return [local_assessment(fm) for fm in records]


def assessment_summary(assessments: list[VisualAssessment]) -> dict[str, int]:
    return {v: sum(a.camera_inspectable == v for a in assessments) for v in ("yes", "no", "uncertain")} | \
        {"approved": sum(a.status == "approved" for a in assessments)}

