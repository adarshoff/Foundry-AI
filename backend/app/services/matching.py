"""Risk-to-control relation matching.

1. ``generate_candidates`` – deterministic pre-selection (process step,
   component, lexical/concept similarity). Keeps Gemini prompts small and makes
   the candidate set reproducible.
2. Judges decide whether each candidate *relates to* the failure mode:
   * ``GeminiJudge`` – semantic judgement on Vertex AI with verified citations.
   * ``local_judge`` – concept-thesaurus adapter for offline development.
   * ``keyword_judge`` – plain token overlap (evaluation baseline).

Judges never decide adequacy; completeness is decided by ``validation.py``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from ..llm import GeminiClient, untrusted
from ..schemas import ControlLink, ControlPlanRecord, FMEARecord, Provenance
from .text import DETECTION_WORDS, PREVENTION_WORDS, concepts, jaccard, quote_in, stem, step_key, tokens


def fm_text(fm: FMEARecord) -> str:
    """Core failure description used for lexical matching (effects describe consequences, not the control target)."""
    return " ; ".join(x for x in (fm.failure_mode, fm.potential_cause) if x)


def fm_full_text(fm: FMEARecord) -> str:
    parts = [
        f"Process step: {fm.process_step}", f"Component: {fm.component_id}", f"Failure mode: {fm.failure_mode}",
        f"Effect: {fm.failure_effect}", f"Cause: {fm.potential_cause}",
        f"FMEA prevention controls: {fm.prevention_controls}", f"FMEA detection controls: {fm.detection_controls}",
    ]
    return "\n".join(p for p in parts if not p.endswith(": None"))


def cp_text(cp: ControlPlanRecord) -> str:
    return " ; ".join(x for x in (cp.characteristic, cp.control_method, cp.inspection_type) if x)


def cp_full_text(cp: ControlPlanRecord) -> str:
    parts = [
        f"Process step: {cp.process_step}", f"Component: {cp.component_id}", f"Characteristic: {cp.characteristic}",
        f"Method: {cp.control_method}", f"Inspection type: {cp.inspection_type}",
        f"Specification: {cp.acceptance_criteria}", f"Frequency: {cp.frequency}",
        f"Reaction plan: {cp.reaction_plan}", f"Equipment: {cp.linked_equipment}",
    ]
    return "\n".join(p for p in parts if not p.endswith(": None"))


def _stems(text: str) -> set[str]:
    return {stem(t) for t in tokens(text)}


def lexical_similarity(fm: FMEARecord, cp: ControlPlanRecord) -> float:
    return jaccard(fm_features(fm)[2], control_features(cp)[2])


# Text features are computed once per record: a 1,000-row FMEA against an 800-item control plan is ~800k pairs.
Features = tuple[str | None, str, set[str], set[str]]  # step key, component, lexical stems, concepts


def fm_features(fm: FMEARecord) -> Features:
    fm_side = fm_text(fm) + " " + (fm.prevention_controls or "") + " " + (fm.detection_controls or "")
    return (step_key(fm.process_step), (fm.component_id or "").strip().lower(), _stems(fm_side),
            concepts(fm_text(fm)))


def control_features(cp: ControlPlanRecord) -> Features:
    return (step_key(cp.process_step), (cp.component_id or "").strip().lower(), _stems(cp_text(cp)),
            concepts(cp_text(cp)))


def _score(f: Features, c: Features) -> float:
    same_step = 1.0 if f[0] and f[0] == c[0] else 0.0
    same_comp = 1.0 if f[1] and c[1] and f[1] == c[1] else 0.0
    return round(0.4 * same_step + 0.2 * same_comp + 0.25 * jaccard(f[2], c[2]) + 0.15 * jaccard(f[3], c[3]), 4)


def candidate_score(fm: FMEARecord, cp: ControlPlanRecord) -> float:
    return _score(fm_features(fm), control_features(cp))


def generate_candidates(fm: FMEARecord, controls: list[ControlPlanRecord], top_k: int,
                        features: list[Features] | None = None) -> list[tuple[ControlPlanRecord, float]]:
    """``features``: ``[control_features(cp) for cp in controls]``, computed once when scoring many failure modes."""
    feats = features if features is not None else [control_features(cp) for cp in controls]
    f = fm_features(fm)
    scored = [(cp, _score(f, c)) for cp, c in zip(controls, feats)]
    scored = [x for x in scored if x[1] > 0.02]
    scored.sort(key=lambda x: x[1], reverse=True)
    chosen = scored[:top_k]
    if f[0]:  # always consider every control documented at the same step
        step_of = {id(cp): c[0] for cp, c in zip(controls, feats)}
        for cp, score in scored[top_k:]:
            if step_of[id(cp)] == f[0] and len(chosen) < top_k + 4:
                chosen.append((cp, score))
    return chosen


def infer_control_type(cp: ControlPlanRecord) -> Literal["prevention", "detection", "unknown"]:
    words = set(tokens(cp_text(cp)))
    d, p = len(words & DETECTION_WORDS), len(words & PREVENTION_WORDS)
    if d > p:
        return "detection"
    if p > d:
        return "prevention"
    return "unknown"


# ---------------------------------------------------------------------------
# Local / baseline judges
# ---------------------------------------------------------------------------


VISIBLE_DEFECT_CONCEPTS = {"crack", "damage", "burn", "fill", "void", "flash", "contamination"}


def local_judge(fm: FMEARecord, cp: ControlPlanRecord, score: float, fallback_reason: str | None = None) -> ControlLink:
    """Concept-thesaurus relation judge (development adapter, not Gemini)."""
    fm_c, cp_c = concepts(fm_text(fm)), concepts(cp_text(cp))
    shared = fm_c & cp_c
    lex = lexical_similarity(fm, cp)
    same_step = bool(step_key(fm.process_step)) and step_key(fm.process_step) == step_key(cp.process_step)
    same_comp = bool(fm.component_id and cp.component_id and fm.component_id.lower() == cp.component_id.lower())
    local = same_step or same_comp
    if (len(shared) >= 2 and (local or len(shared) >= 3)) or (shared and lex >= 0.15 and local):
        relation = "addresses"
    elif (shared and (same_step or same_comp)) or lex >= 0.12:
        relation = "partially_addresses"
    else:
        relation = "unrelated"
    rationale = (f"Shared engineering concepts: {', '.join(sorted(shared))}." if shared
                 else f"Token overlap {lex:.2f}; no shared engineering concepts.")
    if relation == "unrelated" and same_step and fm_c & VISIBLE_DEFECT_CONCEPTS and "appearance" in cp_c:
        # A general visual check at the same step is relevant to a specific visible defect, but does not
        # establish that this defect / location is covered.
        relation = "partially_addresses"
        rationale = "General visual control at the same process step; it does not specifically target this defect."
    return ControlLink(
        control_id=cp.id, relation=relation, control_type=infer_control_type(cp), rationale=rationale,
        candidate_score=score, fmea_quote=fm.failure_mode or "", control_quote=cp.characteristic or cp.control_method or "",
        evidence_verified=True, judged_by=Provenance(provider="local_rules", fallback_reason=fallback_reason),
    )


def keyword_judge(fm: FMEARecord, cp: ControlPlanRecord, score: float) -> ControlLink:
    """Evaluation baseline: plain token overlap, no synonyms, no semantics."""
    overlap = _stems(fm_text(fm)) & _stems(cp_text(cp))
    lex = jaccard(_stems(fm_text(fm)), _stems(cp_text(cp)))
    relation = "addresses" if len(overlap) >= 2 or lex >= 0.2 else ("partially_addresses" if overlap else "unrelated")
    return ControlLink(
        control_id=cp.id, relation=relation, control_type=infer_control_type(cp),
        rationale=f"Shared keywords: {', '.join(sorted(overlap)) or 'none'}", candidate_score=score,
        fmea_quote=fm.failure_mode or "", control_quote=cp.characteristic or "", evidence_verified=True,
        judged_by=Provenance(provider="keyword"),
    )


# ---------------------------------------------------------------------------
# Gemini judge
# ---------------------------------------------------------------------------


class _Judgment(BaseModel):
    candidate: str
    relation: Literal["addresses", "partially_addresses", "unrelated"]
    control_type: Literal["prevention", "detection", "unknown"]
    rationale: str
    fmea_quote: str
    control_quote: str


class _JudgeResult(BaseModel):
    judgments: list[_Judgment]


JUDGE_SYSTEM = """Task: decide whether each candidate control-plan item is aimed at the given FMEA failure mode.
- "addresses": the control is intended to prevent the stated cause or detect the stated failure mode, even if
  it uses different terminology (e.g. "insufficient tightening force" vs "assembly torque verification").
- "partially_addresses": related characteristic, but it targets a different aspect, cause or only part of the risk.
- "unrelated": no meaningful engineering relationship.
Do NOT judge whether the control is adequate or completely documented (limits, frequency, reaction plan are
checked separately by deterministic rules). A control at a different process step can still address the
failure mode; judge the technical relationship only.
fmea_quote and control_quote must be short verbatim spans copied from the respective data blocks."""


class GeminiJudge:
    def __init__(self, llm: GeminiClient):
        self.llm = llm

    def judge(self, fm: FMEARecord, candidates: list[tuple[ControlPlanRecord, float]]) -> list[ControlLink]:
        if not candidates:
            return []
        ids = {f"C{i + 1}": (cp, score) for i, (cp, score) in enumerate(candidates)}
        blocks = "\n\n".join(f"[{cid}]\n{cp_full_text(cp)}" for cid, (cp, _) in ids.items())
        prompt = (
            "FMEA failure mode:\n" + untrusted("fmea", fm_full_text(fm))
            + "\n\nCandidate control-plan items:\n" + untrusted("control_plan", blocks)
            + f"\n\nReturn one judgment per candidate id ({', '.join(ids)})."
        )
        result = self.llm.generate(purpose="semantic_match", prompt=prompt, schema=_JudgeResult, system=JUDGE_SYSTEM)
        links: list[ControlLink] = []
        seen: set[str] = set()
        fm_source = fm_full_text(fm) + "\n" + fm.source.text
        for j in result.judgments:
            if j.candidate not in ids or j.candidate in seen:
                continue  # ignore hallucinated / duplicate ids
            seen.add(j.candidate)
            cp, score = ids[j.candidate]
            verified = quote_in(j.control_quote, cp_full_text(cp), cp.source.text) and \
                quote_in(j.fmea_quote, fm_source)
            links.append(ControlLink(
                control_id=cp.id, relation=j.relation, control_type=j.control_type, rationale=j.rationale[:600],
                candidate_score=score, fmea_quote=j.fmea_quote[:300], control_quote=j.control_quote[:300],
                evidence_verified=verified, judged_by=self.llm.provenance(),
            ))
        return links
