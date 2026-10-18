"""ADK Workflow 1 (document_to_findings) with a scripted Gemini stand-in.

The scripted model behaves like an LLM using tools: it reads its own previous tool responses and issues the next
calls. Some calls are deliberately wrong (hallucinated ids, unverifiable quotes, invented numbers, skipped steps)
to prove the tools reject them and that every call is persisted on the AgentRun.
"""

from __future__ import annotations

import io
import json
import re
import warnings

import pytest
from fastapi.testclient import TestClient
from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types
from openpyxl import Workbook

from app.main import app
from app.schemas import AuditRun, Finding, VisualAssessment
from app.services.agents.document_workflow import MAX_JUDGE_ROUNDS
from app.services.agents.evaluation import tool_usage_metrics
from app.services.agents.runtime import load_agent_run, set_agent_model
from conftest import DOOR, REFERENCE

client = TestClient(app)
H = {"X-User": "Quality Engineer"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOOR_REF = json.loads((REFERENCE / "door_handle_sample" / "reference.json").read_text(encoding="utf-8"))
EXPECTED_CONTROLS = {lab["fmea_key"]: set(lab["expected_controls"]) for lab in DOOR_REF["labels"]}
# Expert judgement encoded for the stand-in: a general visual inspection only partially addresses the crack at
# the mounting joint (reference scenario of DH-01).
PARTIAL = {"Crack at the thin mounting joint near the handle base"}


def call(name: str, **args) -> types.Part:
    return types.Part(function_call=types.FunctionCall(name=name, args=args))


class ScriptedGemini(BaseLlm):
    """Deterministic stand-in for Gemini that drives the Foundry tools like an agent would."""

    model: str = "scripted-gemini"
    behaviour: dict = {}
    calls: int = 0

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False):
        self.calls += 1
        system = str(llm_request.config.system_instruction or "")
        agent = re.search(r"AGENT: (\w+)", system).group(1)
        last = llm_request.contents[-1] if llm_request.contents else None
        responses = [p.function_response for p in (last.parts or [])] if last else []
        responses = [r for r in responses if r is not None]
        parts = getattr(self, f"_{agent}")(responses)
        yield LlmResponse(content=types.Content(role="model", parts=parts or [types.Part(text="DONE")]))

    # -- per-agent policies ---------------------------------------------------------------------------------
    def _schema_mapper(self, rs):
        if not rs:
            return [call("list_unresolved_columns")]
        if rs[0].name == "list_unresolved_columns":
            out = [call("propose_column_mapping", column_ref="nope|x|1", field="severity", confidence=1.0,
                        reason="hallucinated column")]
            for col in rs[0].response["columns"]:
                field, conf = self.behaviour.get("mapping", {}).get(col["header"], ("none", 0.5))
                out.append(call("propose_column_mapping", column_ref=col["column_ref"], field=field,
                                confidence=conf, reason=f"header '{col['header']}'"))
            return out
        return None

    def _inspectability_assessor(self, rs):
        if not rs:
            return [call("list_failure_modes")]
        if rs[0].name == "list_failure_modes":
            out = []
            for fm in rs[0].response["failure_modes"]:
                text = fm["failure_mode"] or ""
                if "crack" in text.lower():
                    out.append(call("record_inspectability", fmea_record_id=fm["fmea_record_id"], camera_inspectable="yes",
                                    defect_category="crack", location_quote="near the handle base",
                                    evidence_quote=text, basis="visible fracture"))
                elif "moisture" in text.lower():
                    out.append(call("record_inspectability", fmea_record_id=fm["fmea_record_id"], camera_inspectable="no",
                                    defect_category="none", location_quote="", evidence_quote="moisture content",
                                    basis="property not visible"))
                elif "scratch" in text.lower():  # invented evidence: must be downgraded to uncertain
                    out.append(call("record_inspectability", fmea_record_id=fm["fmea_record_id"], camera_inspectable="yes",
                                    defect_category="scratch", location_quote="on the hidden rib",
                                    evidence_quote="deep gouges reported by customers", basis="visible"))
            return out
        return None

    def _relation_judge(self, rs):
        if not rs:
            return [call("list_pending_failure_modes")]
        first = rs[0]
        if first.name == "list_pending_failure_modes":
            pending = first.response["pending"]
            if not pending:
                return None
            if self.behaviour.get("stop_after_first_page") and self.behaviour.setdefault("_pages", 0) >= 1:
                return None  # agent gives up early -> bounded loop + visible fallback
            self.behaviour["_pages"] = self.behaviour.get("_pages", 0) + 1
            pending = pending[: self.behaviour.get("max_per_page", len(pending))]
            out = [call("record_relation", fmea_record_id=pending[0]["fmea_record_id"], candidate_id="C1",
                        relation="addresses", control_type="detection", rationale="skipped retrieval",
                        fmea_quote="x", control_quote="y")]  # order violation: rejected
            out += [call("get_candidate_controls", fmea_record_id=p["fmea_record_id"]) for p in pending]
            return out
        if first.name == "record_relation":
            rs = [r for r in rs if r.name == "get_candidate_controls"]
            first = rs[0] if rs else first
        if first.name == "get_candidate_controls":
            out = []
            for r in rs:
                fm_text = r.response["failure_mode"]
                fid = self._fid_from(fm_text)
                key = re.search(r"Failure mode: (.+)", fm_text).group(1)
                expected = self._expected_for(key)
                for c in r.response["candidates"]:
                    char = re.search(r"Characteristic: (.+)", c["control"])
                    rel = ("partially_addresses" if key in PARTIAL else "addresses")                         if c["id_in_document"] in expected else "unrelated"
                    out.append(call("record_relation", fmea_record_id=fid, candidate_id=c["candidate_id"],
                                    relation=rel, control_type="detection", rationale="engineering judgement",
                                    fmea_quote=key[:40], control_quote=(char.group(1) if char else c["control"])[:40]))
                out.append(call("record_relation", fmea_record_id=fid, candidate_id="C99", relation="addresses",
                                control_type="detection", rationale="hallucinated candidate", fmea_quote=key[:20],
                                control_quote="x"))
                out.append(call("mark_failure_mode_judged", fmea_record_id=fid))
            return out
        if first.name == "mark_failure_mode_judged":
            return [call("list_pending_failure_modes")]
        return None

    def _finding_explainer(self, rs):
        if not rs:
            return [call("get_findings_to_explain")]
        if rs[0].name == "get_findings_to_explain":
            out = []
            for i, f in enumerate(rs[0].response["findings"]):
                text = ("The documented control does not establish complete coverage for this failure mode; "
                        "engineering review is recommended.")
                if i == 0:
                    text += " A torque of 45 Nm should be specified."  # invented value: must be rejected
                out.append(call("submit_explanation", finding_ref=f["finding_ref"], explanation=text))
            return out
        return None

    # helpers
    _fid_map: dict = {}

    def _fid_from(self, fm_text):
        return self._fid_map[re.search(r"Failure mode: (.+)", fm_text).group(1)]

    def _expected_for(self, failure_mode_text):
        key = next(k for k, v in self.behaviour["fm_keys"].items() if v == failure_mode_text)
        return EXPECTED_CONTROLS.get(key, set())


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _project_with_door_docs(fmea_bytes=None, fmea_name="pfmea.xlsx"):
    pid = client.post("/api/projects", json={"name": "ADK project"}, headers=H).json()["id"]
    f = client.post(f"/api/projects/{pid}/documents", headers=H, data={"kind": "fmea"},
                    files={"file": (fmea_name, fmea_bytes or (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes(),
                                    XLSX)}).json()
    c = client.post(f"/api/projects/{pid}/documents", headers=H, data={"kind": "control_plan"},
                    files={"file": ("cp.pdf", (DOOR / "ControlPlan_DoorHandle_DH2210_RevA.pdf").read_bytes(),
                                    "application/pdf")}).json()
    return pid, f, c


def _scripted(isolated, pid, fmea_doc_id, **behaviour):
    from app.schemas import FMEARecord

    model = ScriptedGemini(behaviour=behaviour)
    fms = isolated.list(FMEARecord, parent_id=fmea_doc_id)
    model.behaviour["fm_keys"] = {fm.key: fm.failure_mode for fm in fms}
    ScriptedGemini._fid_map = {fm.failure_mode: fm.id for fm in fms}
    set_agent_model(model)
    return model


def _run(pid, f, c):
    r = client.post(f"/api/projects/{pid}/agent-runs", headers=H,
                    json={"fmea_document_id": f["id"], "control_plan_document_id": c["id"]})
    assert r.status_code == 201, r.text
    return client.get(f"/api/projects/{pid}/agent-runs/{r.json()['id']}").json()


# ---------------------------------------------------------------------------


def test_catalog_reports_installed_adk_and_workflows():
    cat = client.get("/api/agents/catalog").json()
    import google.adk

    assert cat["adk_version"] == google.adk.__version__
    wf = {w["workflow"]: w for w in cat["workflows"]}
    assert wf["document_to_findings"]["status"] == "implemented"
    assert {"schema_mapper", "relation_judge"} <= set(wf["document_to_findings"]["agents"])


def test_workflow_uses_no_deprecated_adk_agents(isolated):
    pid, f, c = _project_with_door_docs()
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        run = _run(pid, f, c)
    assert run["status"] == "completed"


def test_deterministic_workflow_matches_direct_audit(isolated):
    """Without a model, the ADK graph runs deterministic nodes and reproduces the direct hybrid audit."""
    pid, f, c = _project_with_door_docs()
    run = _run(pid, f, c)
    assert run["status"] == "completed" and run["provider"]["provider"] == "local_rules"
    nodes = [s["node"] for s in run["steps"]]
    assert nodes[:2] == ["understand_documents", "apply_mappings"] and nodes[-1] == "persist_findings"
    agent_audit = isolated.get(AuditRun, run["outputs"]["audit_run_id"])
    direct = client.post(f"/api/projects/{pid}/audits", headers=H,
                         json={"fmea_document_id": f["id"], "control_plan_document_id": c["id"]}).json()
    a = {x.fmea_key: x.classification for x in isolated.list(Finding, parent_id=agent_audit.id)}
    b = {x.fmea_key: x.classification for x in isolated.list(Finding, parent_id=direct["id"])}
    assert a == b and len(a) == 8


def test_agent_workflow_with_scripted_gemini_is_grounded_and_recorded(isolated):
    pid, f, c = _project_with_door_docs()
    model = _scripted(isolated, pid, f["id"])
    run = _run(pid, f, c)
    assert run["status"] == "completed", run
    assert run["provider"] == {"provider": "gemini", "model": "scripted-gemini", "fallback_reason": None}
    assert run["llm_calls"] == model.calls > 0

    calls = run["tool_calls"]
    rejected = {(c_["tool"], c_["reason"]) for c_ in calls if not c_["accepted"]}
    assert ("record_relation", "candidates not retrieved first") in rejected  # tool-order rule enforced
    assert ("record_relation", "candidate not in the set / bad relation") in rejected  # hallucinated C99
    assert any(t == "submit_explanation" and r.startswith("unsupported values") for t, r in rejected)
    assert all(c_["source_refs"] for c_ in calls if c_["accepted"] and c_["tool"] == "record_relation")

    findings = {x.fmea_key: x for x in isolated.list(Finding, parent_id=run["outputs"]["audit_run_id"])}
    labels = {lab["fmea_key"]: lab["expected_class"] for lab in DOOR_REF["labels"]}
    correct = sum(findings[k].classification.value == v for k, v in labels.items())
    # With correct relation judgements the deterministic classification reproduces the reference labels,
    # including DH-08 (no control at the degating step) that the local adapter misjudges.
    assert findings["DH-08"].classification.value == "no_matching_control"
    assert correct == len(labels)
    assert findings["DH-02"].links[0].judged_by.provider == "gemini" and findings["DH-02"].links[0].evidence_verified
    grounded = [x for x in findings.values() if x.explanation_provenance and x.explanation_provenance.provider == "gemini"]
    assert grounded and all("45" not in x.explanation for x in findings.values())

    va = {a.fmea_key: a for a in isolated.list(VisualAssessment, project_id=pid)}
    assert va["DH-01"].camera_inspectable == "yes" and va["DH-01"].provenance.provider == "gemini"
    assert va["DH-01"].location_text == "near the handle base"
    assert va["DH-04"].camera_inspectable == "uncertain" and not va["DH-04"].evidence_verified  # invented evidence
    assert va["DH-06"].camera_inspectable == "no"

    metrics = tool_usage_metrics(load_agent_run(isolated, run["id"]), len(findings))
    assert metrics["order_violations"] >= 1 and metrics["agent_coverage"] == 1.0
    assert metrics["loop_within_bound"] and metrics["relation_quote_verification_rate"] > 0.5
    assert metrics["explanations_rejected"] == 1


def test_bounded_review_loop_falls_back_visibly(isolated):
    """An agent that stops early is re-invoked at most MAX_JUDGE_ROUNDS times; the rest is judged by the
    deterministic adapter with recorded uncertainty."""
    pid, f, c = _project_with_door_docs()
    _scripted(isolated, pid, f["id"], stop_after_first_page=True, max_per_page=2)
    run = _run(pid, f, c)
    assert run["status"] == "completed"
    assert run["loop_rounds"] == MAX_JUDGE_ROUNDS
    check_steps = [s for s in run["steps"] if s["node"] == "coverage_check"]
    assert len(check_steps) == MAX_JUDGE_ROUNDS and "by fallback" in check_steps[-1]["detail"]
    findings = isolated.list(Finding, parent_id=run["outputs"]["audit_run_id"])
    assert any(any("local rules adapter" in u for u in x.uncertainty) for x in findings)


def test_schema_mapping_agent_and_human_gate(isolated):
    """Unfamiliar template: the agent proposes mappings through the tool; confident ones are applied, an
    ambiguous one stops the workflow at the human gate (no audit from an unreviewed interpretation)."""
    headers = ["Lfd. Nr.", "Prozessschritt", "Bauteil", "Fehlerart", "Fehlerfolge", "B", "Fehlerursache", "A",
               "Vermeidungsmassnahme", "Entdeckungsmassnahme", "E"]
    rows = [["G-1", "OP20 Spritzgiessen", "MJ-110", "Riss am Befestigungsdom", "Griff bricht ab", 9,
             "Eigenspannung", 4, "Fuellsimulation", "Sichtpruefung", 6]]
    pid, f, c = _project_with_door_docs(_xlsx([headers] + rows), "firma.xlsx")
    assert f["status"] == "mapping_review"  # upload path is deterministic: no direct Gemini call
    mapping = {"Lfd. Nr.": ("record_id", 0.95), "Prozessschritt": ("process_step", 0.9),
               "Bauteil": ("component_id", 0.9), "Fehlerart": ("failure_mode", 0.95),
               "Fehlerfolge": ("failure_effect", 0.6),  # ambiguous -> engineer
               "B": ("severity", 0.85), "Fehlerursache": ("potential_cause", 0.9), "A": ("occurrence", 0.85),
               "Vermeidungsmassnahme": ("prevention_controls", 0.9),
               "Entdeckungsmassnahme": ("detection_controls", 0.9), "E": ("detection", 0.85)}
    model = ScriptedGemini(behaviour={"mapping": mapping, "fm_keys": {}})
    set_agent_model(model)
    run = _run(pid, f, c)
    assert run["status"] == "awaiting_review" and run["outputs"]["awaiting"] == "column_mapping_review"
    assert [s["node"] for s in run["steps"]][-1] == "human_mapping_gate"
    assert not isolated.list(AuditRun, project_id=pid)  # gate: nothing audited
    doc = client.get(f"/api/projects/{pid}/documents/{f['id']}/schema-mapping").json()
    cols = {x["header"]: x for x in doc["columns"]}
    assert cols["Fehlerart"]["status"] == "accepted" and cols["Fehlerart"]["method"] == "gemini"
    assert cols["Fehlerfolge"]["status"] == "needs_review" and cols["Fehlerfolge"]["field"] == "failure_effect"
    assert any(not x["accepted"] and x["reason"] == "unknown column_ref" for x in run["tool_calls"])
    records = client.get(f"/api/projects/{pid}/documents/{f['id']}/records").json()
    assert records[0]["failure_mode"] == "Riss am Befestigungsdom" and records[0]["severity"] == 9

    # Engineer resolves the ambiguous column; the workflow then completes.
    table = cols["Fehlerfolge"]["table"]
    client.put(f"/api/projects/{pid}/documents/{f['id']}/schema-mapping", headers=H, json={
        "decisions": [{"table": table, "column": cols["Fehlerfolge"]["column"], "field": "failure_effect"}]})
    set_agent_model(None)
    run2 = _run(pid, f, c)
    assert run2["status"] == "completed"


def test_live_model_failure_falls_back_with_recorded_reason(isolated):
    class Broken(BaseLlm):
        model: str = "gemini-2.5-flash"

        async def generate_content_async(self, llm_request, stream=False):
            raise PermissionError("403 PERMISSION_DENIED: billing not enabled")
            yield  # pragma: no cover

    pid, f, c = _project_with_door_docs()
    set_agent_model(Broken())
    run = _run(pid, f, c)
    assert run["status"] == "completed"
    assert run["provider"]["provider"] == "local_rules" and "billing" in run["provider"]["fallback_reason"]
    assert any(s["status"] == "failed" for s in run["steps"])
    audit = isolated.get(AuditRun, run["outputs"]["audit_run_id"])
    assert audit.provenance.fallback_reason and "billing" in audit.provenance.fallback_reason


def test_sample_loading_runs_the_adk_workflow():
    r = client.post("/api/samples/door_handle/load", headers=H).json()
    runs = client.get(f"/api/projects/{r['id']}/agent-runs").json()
    assert len(runs) == 1 and runs[0]["workflow"] == "document_to_findings" and runs[0]["status"] == "completed"
    audits = client.get(f"/api/projects/{r['id']}/audits").json()
    assert audits[0]["id"] == runs[0]["outputs"]["audit_run_id"]


@pytest.mark.parametrize("ref_set", ["door_handle_sample"])
def test_agent_evaluation_harness(ref_set):
    from app.services.agents.evaluation import evaluate_reference_sets

    report = evaluate_reference_sets([ref_set])
    [entry] = report["sets"]
    assert entry["status"] == "completed"
    assert entry["quality"]["classification_accuracy"] == 0.875  # measured: deterministic adapter on this set
    assert entry["tool_usage"]["tool_calls"] == 0  # no agents ran without a model
