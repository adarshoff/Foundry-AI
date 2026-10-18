"""ADK Workflows 3 (defect specification) and 4 (plausibility review) with a scripted Gemini stand-in."""

from __future__ import annotations

import re

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types

from app.schemas import AgentRun, DefectSpec, SyntheticImage
from app.services.agents.runtime import load_agent_run, set_agent_model
from test_agents import _project_with_door_docs, call
from test_vision import PART, TINY, _upload_image, client, product  # noqa: F401

H = {"X-User": "Quality Engineer"}


class ScriptedVision(BaseLlm):
    model: str = "scripted-gemini"
    images_seen: list = []
    reviewed: list = []

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False):
        system = str(llm_request.config.system_instruction or "")
        agent = re.search(r"AGENT: (\w+)", system).group(1)
        last = llm_request.contents[-1] if llm_request.contents else None
        rs = [p.function_response for p in (last.parts or [])] if last else []
        rs = [r for r in rs if r is not None]
        parts = getattr(self, f"_{agent}")(llm_request, rs)
        yield LlmResponse(content=types.Content(role="model", parts=parts or [types.Part(text="DONE")]))

    def _defect_spec_agent(self, req, rs):
        if not rs:
            return [call("list_spec_requests")]
        if rs[0].name == "list_spec_requests":
            out = [call("propose_spec", assessment_id="nope", appearance="x", size_min=0.1, size_max=0.2, constraints=[])]
            for r in rs[0].response["requests"]:
                aid = r["assessment_id"]
                out.append(call("propose_spec", assessment_id=aid, appearance="fine crack", size_min=0.005, size_max=0.6,
                                constraints=[]))  # inverted bounds
                out.append(call("propose_spec", assessment_id=aid, appearance="a thin dark crack about 2.5 mm wide along the joint edge", size_min=0.05,
                                size_max=0.1, constraints=[]))  # invented value
                out.append(call("propose_spec", assessment_id=aid,
                                appearance="narrow dark fracture line starting at the joint edge",
                                size_min=0.06, size_max=0.14, constraints=["Confirm crack orientation with QE"]))
            return out
        return None

    def _plausibility_reviewer(self, req, rs):
        if rs:
            return None
        user = req.contents[-1]
        imgs = [p for p in user.parts or [] if p.inline_data is not None]
        self.images_seen.append(len(imgs))
        ref = re.search(r"sample_ref: (\S+)", " ".join(p.text or "" for p in user.parts or [])).group(1)
        self.reviewed.append(ref)
        return [call("submit_review", sample_ref="syn_wrong", matches_category=True, in_intended_region=True,
                     plausible_for_material=True, unintended_changes=False, rationale="wrong sample"),
                call("submit_review", sample_ref=ref, matches_category=True, in_intended_region=True,
                     plausible_for_material=len(self.reviewed) % 2 == 1, unintended_changes=False,
                     rationale="thin dark line inside the region")]


def _approved_crack(pid):
    a = next(x for x in client.get(f"/api/projects/{pid}/visual-assessments").json() if x["fmea_key"] == "DH-01")
    client.post(f"/api/projects/{pid}/visual-assessments/{a['id']}/review", headers=H, json={"decision": "approve"})
    return a


def test_w3_defect_spec_agent_validated_and_left_for_engineer_approval(isolated):
    pid, f, c = _project_with_door_docs()
    a = _approved_crack(pid)
    view = client.post(f"/api/projects/{pid}/views", json={"name": "v"}, headers=H).json()["id"]
    region = client.post(f"/api/projects/{pid}/regions", headers=H, json={
        "view_id": view, "name": "Mounting joint", "polygon": PART, "fmea_record_ids": [a["fmea_record_id"]]}).json()
    set_agent_model(ScriptedVision())
    spec = client.post(f"/api/projects/{pid}/specs", headers=H,
                       json={"assessment_id": a["id"], "region_id": region["id"]}).json()
    assert spec["status"] == "draft" and spec["provenance"]["provider"] == "gemini"
    assert spec["appearance"] == "narrow dark fracture line starting at the joint edge"
    assert (spec["variation"]["size_min"], spec["variation"]["size_max"]) == (0.06, 0.14)
    run = load_agent_run(isolated, [r for r in isolated.list(AgentRun, project_id=pid)
                                    if r.workflow == "defect_specification"][0].id)
    assert run.status == "awaiting_review" and run.outputs["spec_ids"] == [spec["id"]]
    rejected = {c_.reason for c_ in run.tool_calls if not c_.accepted}
    assert {"unknown request", "size bounds out of range"} <= rejected
    assert any(r.startswith("values not in the FMEA") for r in rejected)
    # Human gate still applies: no approval while the region is only proposed.
    assert client.post(f"/api/projects/{pid}/specs/{spec['id']}/approve", headers=H).status_code == 409
    # Unapproved assessment never reaches the agent.
    other = next(x for x in client.get(f"/api/projects/{pid}/visual-assessments").json() if x["fmea_key"] == "DH-02")
    assert client.post(f"/api/projects/{pid}/specs", headers=H, json={"assessment_id": other["id"]}).status_code == 409


def test_w4_plausibility_reviewer_sees_images_and_records_screening(isolated):
    pid, f, c = _project_with_door_docs()
    a = _approved_crack(pid)
    view = client.post(f"/api/projects/{pid}/views", json={"name": "v"}, headers=H).json()["id"]
    for s in range(6):
        _upload_image(pid, view, product(500 + s)[0])
    client.post(f"/api/projects/{pid}/images/assign-splits", headers=H)
    region = client.post(f"/api/projects/{pid}/regions", headers=H, json={
        "view_id": view, "name": "Part", "polygon": PART, "fmea_record_ids": [a["fmea_record_id"]]}).json()
    client.post(f"/api/projects/{pid}/regions/{region['id']}/approve", headers=H)
    spec = client.post(f"/api/projects/{pid}/specs", headers=H,
                       json={"assessment_id": a["id"], "region_id": region["id"]}).json()  # deterministic W3
    client.patch(f"/api/projects/{pid}/specs/{spec['id']}", headers=H, json={"variation": {
        "size_min": 0.15, "size_max": 0.25, "width_min": 0.01, "width_max": 0.02, "intensity_min": 0.6,
        "intensity_max": 0.9, "count_min": 1, "count_max": 1}})
    client.post(f"/api/projects/{pid}/specs/{spec['id']}/approve", headers=H)
    model = ScriptedVision(images_seen=[], reviewed=[])
    set_agent_model(model)
    b = client.post(f"/api/projects/{pid}/generation-batches", headers=H, json={
        "strategy": "fmea_guided", "spec_ids": [spec["id"]], "per_image": 1, "generator": "local"}).json()
    job = client.get(f"/api/projects/{pid}/jobs/{b['job_id']}").json()
    assert job["status"] == "succeeded", job
    samples = isolated.list(SyntheticImage, parent_id=b["id"])
    screened = [s for s in samples if s.gemini_review is not None]
    assert screened and len(screened) == len(model.reviewed)
    assert set(model.images_seen) == {3}  # source, generated, intended region
    assert screened[0].gemini_review.provenance.provider == "gemini"
    assert any(not s.gemini_review.plausible_for_material for s in screened)
    run = load_agent_run(isolated, next(r.id for r in isolated.list(AgentRun, project_id=pid)
                                        if r.workflow == "plausibility_review"))
    assert run.status == "awaiting_review" and run.outputs["reviewed"] == len(screened)
    assert any(c_.reason == "not the presented sample" for c_ in run.tool_calls if not c_.accepted)
    assert all(s.status == "candidate" for s in samples)  # Stage C (engineer) still decides admission
    assert DefectSpec  # imported for clarity of the chain


class ScriptedQuality(BaseLlm):
    model: str = "scripted-gemini"

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False):
        system = str(llm_request.config.system_instruction or "")
        agent = re.search(r"AGENT: (\w+)", system).group(1)
        last = llm_request.contents[-1] if llm_request.contents else None
        rs = [p.function_response for p in (last.parts or [])] if last else []
        rs = [r for r in rs if r is not None]
        parts = getattr(self, f"_{agent}")(rs)
        yield LlmResponse(content=types.Content(role="model", parts=parts or [types.Part(text="DONE")]))

    def _corrective_action_agent(self, rs):
        if not rs:
            return [call("get_action_context")]
        r = rs[0]
        draft = dict(identified_issue="The related control lacks documented acceptance criteria and a reaction plan.",
                     potential_impact="The failure mode may not be detected or contained consistently.",
                     requires_engineering_confirmation=["Acceptance criteria", "Reaction plan"],
                     supporting_evidence=["Torque monitoring by DC nutrunner"])
        if r.name == "get_action_context":
            return [call("submit_draft", proposed_improvement="Specify a final torque of 45 Nm and certify the station.",
                         source_reference_labels=["FMEA", "CONTROL-9"], **draft)]
        if r.name == "submit_draft" and not r.response.get("accepted"):
            return [call("submit_draft", proposed_improvement="Document the applicable torque limits and an "
                         "out-of-range reaction procedure for the related control.",
                         source_reference_labels=["FMEA", "CONTROL-1"], **draft)]
        return None


def test_w6_corrective_action_agent_retries_after_validation_and_stays_draft(isolated):
    r = client.post("/api/samples/brake_corner_module/load", headers=H).json()
    pid = r["id"]
    run_id = client.get(f"/api/projects/{pid}/agent-runs").json()[0]["outputs"]["audit_run_id"]
    fm003 = next(v for v in client.get(f"/api/projects/{pid}/audits/{run_id}/findings").json()
                 if v["fmea"]["record_id"] == "FM-003")
    set_agent_model(ScriptedQuality())
    ca = client.post(f"/api/projects/{pid}/findings/{fm003['finding']['id']}/actions", headers=H)
    assert ca.status_code == 201, ca.text
    ca = ca.json()
    assert ca["status"] == "draft" and ca["provenance"]["provider"] == "gemini" and ca["validation"]["passed"]
    assert "45" not in ca["current"]["proposed_improvement"] and "certif" not in ca["current"]["proposed_improvement"]
    run = load_agent_run(isolated, next(x.id for x in isolated.list(AgentRun, project_id=pid)
                                        if x.workflow == "corrective_action"))
    first = [c_ for c_ in run.tool_calls if c_.tool == "submit_draft"]
    assert [c_.accepted for c_ in first] == [False, True]  # invented torque + certification + bad ref, then fixed
    assert run.status == "awaiting_review" and run.outputs["action_id"] == ca["id"]
    assert [h["action"] for h in ca["history"]] == ["generated", "edited"]


def test_w6_without_model_keeps_deterministic_template(isolated):
    r = client.post("/api/samples/brake_corner_module/load", headers=H).json()
    pid = r["id"]
    run_id = client.get(f"/api/projects/{pid}/agent-runs").json()[0]["outputs"]["audit_run_id"]
    f = next(v for v in client.get(f"/api/projects/{pid}/audits/{run_id}/findings").json()
             if v["fmea"]["record_id"] == "FM-005")
    ca = client.post(f"/api/projects/{pid}/findings/{f['finding']['id']}/actions", headers=H).json()
    assert ca["provenance"]["provider"] == "local_rules" and "Define a prevention" in ca["current"]["proposed_improvement"]
