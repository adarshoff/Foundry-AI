"""ADK Workflows 3 and 4 (visual inspection).

W3 defect_specification
  START → load_requests ─┬ "llm"   → spec_agent (LlmAgent) → finalize_specs
                         └ "local" ─────────────────────────→ finalize_specs
  Specs are always created as DRAFT: an engineer must approve them (human gate) before any generation.

W4 plausibility_review (Stage B of the synthetic-sample quality gate)
  START → select_samples → present_sample ─┬ "review" → plausibility_reviewer (LlmAgent) → present_sample
                                           └ "done"   → record_review_summary
  present_sample emits the source image, the generated image and the intended region as the reviewer's input
  (multimodal Content). The verdict is a screening signal only; Stage C (engineer) still decides admission.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import cv2
from fastapi import HTTPException

from ...db import Database
from ...schemas import (
    AgentRun, DefectSpec, FMEARecord, GeminiSampleReview, ImageAsset, ImageRegion, SyntheticImage, VisualAssessment,
)
from ...storage import Storage
from ..text import unsupported_values
from ..vision import workflow as vw
from ..vision.imaging import decode, encode_png
from .runtime import (
    SECURITY_INSTRUCTION, Recorder, adk_version, agent_model, load_agent_run, model_provenance, run_workflow,
)

W3 = "defect_specification"
W4 = "plausibility_review"
REVIEW_MAX_SIDE = 512  # images sent to the reviewer are downscaled to limit tokens


def _new_run(db: Database, project_id: str, workflow: str, actor: str, inputs: dict, model) -> AgentRun:
    run = AgentRun(project_id=project_id, workflow=workflow, created_by=actor, inputs=inputs,
                   provider=model_provenance(model), adk_version=adk_version())
    db.put(run)
    return run


# ---------------------------------------------------------------------------
# W3: defect specification
# ---------------------------------------------------------------------------


@dataclass
class SpecEnv:
    db: Database
    project_id: str
    rec: Recorder
    model: object | None
    actor: str
    requests: dict[str, dict] = field(default_factory=dict)  # assessment_id -> {assessment, fm, region, material}
    proposals: dict[str, dict] = field(default_factory=dict)
    created: list[str] = field(default_factory=list)


SPEC_INSTRUCTION = """AGENT: defect_spec_agent
For each requested failure mode, propose how a synthetic training example of the defect should look on the
product image: a concrete visual appearance description (shape, contrast, edges, orientation), realistic size
bounds for THIS defect (fractions of the shorter image side, between 0.005 and 0.35, max/min ratio at most 8)
and constraints. If a proposal is rejected, correct it and submit again. Use ONLY the FMEA text and the approved region name. Never invent tolerances,
materials or measurements; put open questions into constraints.
1. Call list_spec_requests. 2. Call propose_spec once per request. 3. Reply DONE."""


def _spec_tools(env: SpecEnv):
    rec = env.rec

    def list_spec_requests() -> dict:
        """List the approved, camera-inspectable failure modes that need a defect specification."""
        items = [{"assessment_id": aid, "failure_mode": r["fm"].failure_mode, "cause": r["fm"].potential_cause,
                  "effect": r["fm"].failure_effect, "defect_category": r["assessment"].defect_category,
                  "location_in_fmea": r["assessment"].location_text,
                  "approved_region": r["region"].name if r["region"] else None}
                 for aid, r in env.requests.items()]
        rec.tool("defect_spec_agent", "list_spec_requests", {}, True, f"{len(items)} requests")
        return {"requests": items}

    def propose_spec(assessment_id: str, appearance: str, size_min: float, size_max: float,
                     constraints: list[str]) -> dict:
        """Propose the appearance, size bounds and constraints for one requested defect specification."""
        args = {"assessment_id": assessment_id, "appearance": appearance, "size_min": size_min, "size_max": size_max}
        r = env.requests.get(assessment_id)
        if r is None:
            rec.tool("defect_spec_agent", "propose_spec", args, False, "unknown request")
            return {"accepted": False, "error": "Unknown assessment_id; use list_spec_requests"}
        try:
            lo, hi = float(size_min), float(size_max)
        except (TypeError, ValueError):
            lo = hi = -1.0
        if not (0.005 <= lo < hi <= 0.35) or hi / lo > 8:
            rec.tool("defect_spec_agent", "propose_spec", args, False, "size bounds out of range")
            return {"accepted": False, "error": "Require 0.005 <= size_min < size_max <= 0.35 and size_max / size_min "
                                                "<= 8: propose the realistic range for THIS defect, not the widest one"}
        if len(appearance.split()) < 6:
            rec.tool("defect_spec_agent", "propose_spec", args, False, "appearance too vague")
            return {"accepted": False, "error": "Describe the visible appearance concretely (shape, contrast, edges, "
                                                "orientation) in at least one sentence"}
        fm = r["fm"]
        evidence = " ".join(x for x in (fm.failure_mode, fm.potential_cause, fm.failure_effect, fm.source.text) if x)
        text = " ".join([appearance] + list(constraints or []))
        bad = unsupported_values(text, evidence)
        if bad:
            rec.tool("defect_spec_agent", "propose_spec", args, False, f"values not in the FMEA: {bad}")
            return {"accepted": False, "error": f"Do not invent values: {bad}"}
        env.proposals[assessment_id] = {"appearance": appearance.strip()[:400], "size_min": lo, "size_max": hi,
                                        "constraints": [c.strip()[:200] for c in (constraints or [])[:6] if c.strip()]}
        rec.tool("defect_spec_agent", "propose_spec", args, True, "recorded", [fm.id])
        return {"accepted": True}

    return [list_spec_requests, propose_spec]


def validate_spec_requests(db: Database, project_id: str, items: list[dict]) -> None:
    """Human-gate preconditions, checked before the workflow starts (clean API errors)."""
    for it in items:
        a = db.get(VisualAssessment, it["assessment_id"])
        if a is None or a.project_id != project_id:
            raise HTTPException(404, "Assessment not found")
        if a.status != "approved":
            raise HTTPException(409, "The visual-inspectability assessment must be approved by an engineer first")
        if a.camera_inspectable == "no":
            raise HTTPException(409, "This failure mode was assessed as not camera-inspectable")
        if it.get("region_id"):
            r = db.get(ImageRegion, it["region_id"])
            if r is None or r.project_id != project_id:
                raise HTTPException(404, "Region not found")


def _load_requests(env: SpecEnv, ctx, items: list[dict]) -> dict:
    for it in items:
        a = env.db.get(VisualAssessment, it["assessment_id"])
        region = env.db.get(ImageRegion, it["region_id"]) if it.get("region_id") else None
        env.requests[a.id] = {"assessment": a, "fm": env.db.get(FMEARecord, a.fmea_record_id), "region": region,
                              "region_id": it.get("region_id"), "material": it.get("material")}
    ctx.route = "llm" if env.model is not None else "local"
    env.rec.step("load_requests", detail=f"{len(env.requests)} specification request(s); route={ctx.route}")
    return {"requests": len(env.requests)}


def _finalize_specs(env: SpecEnv, ctx) -> dict:
    for aid, r in env.requests.items():
        spec = vw.draft_spec(env.db, None, r["assessment"], r["region_id"], r["material"], env.actor)  # template
        prop = env.proposals.get(aid)
        if prop is not None:
            spec.appearance = prop["appearance"]
            spec.variation.size_min, spec.variation.size_max = prop["size_min"], prop["size_max"]
            spec.constraints = spec.constraints[:1] + prop["constraints"]
            spec.provenance = model_provenance(env.model)
        elif env.model is not None:
            spec.provenance.fallback_reason = "The agent made no valid proposal; template specification"
        spec.status = "draft"  # human gate: engineer approval required before generation
        env.db.put(spec)
        env.created.append(spec.id)
    env.rec.step("finalize_specs", kind="gate", detail=f"{len(env.created)} draft spec(s) awaiting engineer approval")
    env.rec.finish("awaiting_review", spec_ids=env.created, awaiting="engineer_spec_approval")
    return {"specs": env.created}


def run_defect_specification(db: Database, project_id: str, items: list[dict], actor: str) -> tuple[AgentRun, list[DefectSpec]]:
    from google.adk.agents import Context, LlmAgent
    from google.adk.tools import FunctionTool
    from google.adk.workflow import START, Workflow, node
    from google.genai import types

    validate_spec_requests(db, project_id, items)
    model = agent_model()
    run = _new_run(db, project_id, W3, actor, {"requests": items}, model)
    for attempt in ([model, None] if model is not None else [None]):
        rec = Recorder(db, run)
        env = SpecEnv(db=db, project_id=project_id, rec=rec, model=attempt, actor=actor)

        def fn(name, impl, *extra):
            def run_node(ctx: Context):
                return impl(env, ctx, *extra)
            run_node.__name__ = name
            return node(run_node, name=name)

        load, final = fn("load_requests", _load_requests, items), fn("finalize_specs", _finalize_specs)
        if attempt is not None:
            agent = LlmAgent(name="defect_spec_agent", model=attempt, global_instruction=SECURITY_INSTRUCTION,
                             instruction=SPEC_INSTRUCTION, tools=[FunctionTool(t) for t in _spec_tools(env)],
                             generate_content_config=types.GenerateContentConfig(temperature=0.0))
            edges = [(START, load), (load, {"llm": agent, "local": final}), (agent, final)]
        else:
            edges = [(START, load), (load, {"llm": final, "local": final})]
        try:
            run_workflow(Workflow(name=W3, edges=edges), app_name="foundry")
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
    run = load_agent_run(db, run.id) or run
    return run, [db.get(DefectSpec, sid) for sid in run.outputs.get("spec_ids", [])]  # type: ignore[misc]


# ---------------------------------------------------------------------------
# W4: plausibility review
# ---------------------------------------------------------------------------


@dataclass
class ReviewEnv:
    db: Database
    storage: Storage
    project_id: str
    rec: Recorder
    model: object | None
    queue: list[SyntheticImage] = field(default_factory=list)
    current: SyntheticImage | None = None
    reviewed: int = 0
    presented: int = 0


REVIEW_INSTRUCTION = """AGENT: plausibility_reviewer
You screen ONE synthetic defect sample for a manufacturing inspection dataset. The user turn contains the
request text, then image 1 = original photograph, image 2 = generated image, image 3 = intended edit region
(white). Judge only what is visible. Be strict: if no defect is clearly visible, matches_category is false.
Call submit_review exactly once with your verdict for the sample_ref given, then reply DONE.
This is a screening signal; an engineer makes the final decision."""


def _small(png: bytes) -> bytes:
    img = decode(png)
    h, w = img.shape[:2]
    s = REVIEW_MAX_SIDE / max(h, w)
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    return encode_png(img)


def _review_tools(env: ReviewEnv):
    def submit_review(sample_ref: str, matches_category: bool, in_intended_region: bool,
                      plausible_for_material: bool, unintended_changes: bool, rationale: str) -> dict:
        """Record the plausibility verdict for the sample currently presented."""
        args = {"sample_ref": sample_ref, "matches_category": matches_category,
                "in_intended_region": in_intended_region, "unintended_changes": unintended_changes}
        cur = env.current
        if cur is None or sample_ref != cur.id:
            env.rec.tool("plausibility_reviewer", "submit_review", args, False, "not the presented sample")
            return {"accepted": False, "error": "Review only the sample presented in this turn"}
        cur.gemini_review = GeminiSampleReview(
            matches_category=bool(matches_category), in_intended_region=bool(in_intended_region),
            plausible_for_material=bool(plausible_for_material), unintended_changes=bool(unintended_changes),
            rationale=rationale[:500], provenance=model_provenance(env.model))
        env.db.put(cur)
        env.reviewed += 1
        env.rec.tool("plausibility_reviewer", "submit_review", args, True, "recorded", [cur.id, cur.base_image_id])
        return {"accepted": True}

    return [submit_review]


def _select(env: ReviewEnv, ctx, batch_id: str, max_samples: int) -> dict:
    samples = [s for s in env.db.list(SyntheticImage, parent_id=batch_id)
               if s.structural_passed and s.gemini_review is None and s.status == "candidate"]
    env.queue = samples[:max_samples]
    env.rec.step("select_samples", detail=f"{len(env.queue)} structurally valid candidate(s) to screen")
    return {"selected": len(env.queue)}


def _present(env: ReviewEnv, ctx) -> Any:
    from google.genai import types

    if not env.queue or env.model is None:
        ctx.route = "done"
        return {"remaining": len(env.queue)}
    s = env.queue.pop(0)
    env.current, env.presented = s, env.presented + 1
    base = env.db.get(ImageAsset, s.base_image_id)
    spec = env.db.get(DefectSpec, s.spec_id) if s.spec_id else None
    text = (f"sample_ref: {s.id}\nRequested defect category: {s.defect_category}\n"
            f"Description: {spec.appearance if spec else vw.APPEARANCE.get(s.defect_category, '')}\n"
            f"Material: {(spec.material if spec else None) or 'not stated'}")
    ctx.output = types.Content(role="user", parts=[
        types.Part(text=text),
        types.Part.from_bytes(data=_small(env.storage.load(base.storage_uri)), mime_type="image/png"),  # type: ignore[union-attr]
        types.Part.from_bytes(data=_small(env.storage.load(s.storage_uri)), mime_type="image/png"),
        types.Part.from_bytes(data=_small(env.storage.load(s.intended_mask_uri)), mime_type="image/png")])
    ctx.route = "review"
    return None


def _summary(env: ReviewEnv, ctx) -> dict:
    env.rec.step("record_review_summary", kind="gate",
                 detail=f"{env.reviewed}/{env.presented} sample(s) screened; engineer review (Stage C) still required")
    env.rec.finish("awaiting_review" if env.reviewed else "completed", reviewed=env.reviewed,
                   presented=env.presented, awaiting="engineer_sample_review")
    return {"reviewed": env.reviewed}


def run_plausibility_review(db: Database, storage: Storage, project_id: str, batch_id: str, actor: str,
                            max_samples: int = 24) -> AgentRun:
    from google.adk.agents import Context, LlmAgent
    from google.adk.tools import FunctionTool
    from google.adk.workflow import START, Workflow, node
    from google.genai import types

    model = agent_model()
    run = _new_run(db, project_id, W4, actor, {"batch_id": batch_id, "max_samples": max_samples}, model)
    rec = Recorder(db, run)
    env = ReviewEnv(db=db, storage=storage, project_id=project_id, rec=rec, model=model)

    def fn(name, impl, *extra):
        def run_node(ctx: Context):
            return impl(env, ctx, *extra)
        run_node.__name__ = name
        return node(run_node, name=name)

    select, present, summary = (fn("select_samples", _select, batch_id, max_samples), fn("present_sample", _present),
                                fn("record_review_summary", _summary))
    if model is not None:
        def count(callback_context, llm_response):
            env.rec.run.llm_calls += 1
            return None

        reviewer = LlmAgent(name="plausibility_reviewer", model=model, global_instruction=SECURITY_INSTRUCTION,
                            instruction=REVIEW_INSTRUCTION, tools=[FunctionTool(t) for t in _review_tools(env)],
                            after_model_callback=count,
                            generate_content_config=types.GenerateContentConfig(temperature=0.0))
        edges = [(START, select, present), (present, {"review": reviewer, "done": summary}), (reviewer, present)]
    else:
        edges = [(START, select, present), (present, {"review": summary, "done": summary})]
        rec.step("plausibility_reviewer", detail="No Gemini model: Stage-B screening not performed")
    try:
        run_workflow(Workflow(name=W4, edges=edges), app_name="foundry")
    except Exception as exc:
        rec.finish("failed", error=f"{type(exc).__name__}: {str(exc)[:300]}")
        raise
    return load_agent_run(db, run.id) or run


__all__ = ["run_defect_specification", "run_plausibility_review"]
