"""End-to-end API workflow on the demo scenario (local rules adapter, no network)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from conftest import DEMO

client = TestClient(app)
H = {"X-User": "Test Engineer"}


@pytest.fixture
def demo():
    r = client.post("/api/samples/brake_corner_module/load", headers=H)
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    runs = client.get(f"/api/projects/{pid}/audits").json()
    assert len(runs) == 1
    return pid, runs[0]


def _findings(pid, run_id):
    return {v["fmea"]["record_id"]: v for v in client.get(f"/api/projects/{pid}/audits/{run_id}/findings").json()}


def test_health_and_status():
    assert client.get("/api/health").json() == {"status": "ok"}
    status = client.get("/api/system/status").json()
    assert status["llm"]["provider"] == "local_rules"


def test_demo_pipeline_produces_evidence_linked_findings(demo):
    pid, run = demo
    assert run["counts"]["total"] == 9
    findings = _findings(pid, run["id"])
    fm003 = findings["FM-003"]
    assert fm003["finding"]["classification"] == "potentially_inadequate"
    primary = fm003["controls"][fm003["finding"]["primary_control_id"]]
    assert primary["record_id"] == "CP-030"
    # evidence references point at the actual source locations
    assert fm003["fmea"]["source"]["sheet"] == "PFMEA" and fm003["fmea"]["source"]["row"] == 9
    assert primary["source"]["page"] == 1
    assert findings["FM-005"]["finding"]["classification"] == "no_matching_control"
    assert findings["FM-002"]["finding"]["classification"] == "documented_coverage"
    summary = client.get(f"/api/projects/{pid}/summary").json()
    assert summary["failure_modes_analyzed"] == 9
    # 7 with the local adapter: FM-004 ("disc runout" vs "rotor wobble") needs a product-specific synonym that
    # the generic vocabulary deliberately does not contain, so it is routed to review (Gemini judges it).
    assert summary["potential_gaps"] == 7
    assert summary["documents"]["total"] == 2
    assert summary["documents"]["processing"] == 0


def test_upload_documents_and_run_audit_via_api():
    pid = client.post("/api/projects", json={"name": "Upload test"}, headers=H).json()["id"]
    with open(DEMO / "PFMEA_BrakeCornerModule_RevA.xlsx", "rb") as fh:
        fmea = client.post(f"/api/projects/{pid}/documents", data={"kind": "fmea"},
                           files={"file": ("pfmea.xlsx", fh)}, headers=H)
    with open(DEMO / "ControlPlan_BrakeCornerModule_RevA.pdf", "rb") as fh:
        cp = client.post(f"/api/projects/{pid}/documents", data={"kind": "control_plan"},
                         files={"file": ("cp.pdf", fh)}, headers=H)
    assert fmea.status_code == 201 and cp.status_code == 201
    assert fmea.json()["extraction"]["record_count"] == 9
    run = client.post(f"/api/projects/{pid}/audits", headers=H, json={
        "fmea_document_id": fmea.json()["id"], "control_plan_document_id": cp.json()["id"]}).json()
    assert run["counts"]["total"] == 9
    # original file can be retrieved for evidence inspection
    f = client.get(f"/api/projects/{pid}/documents/{cp.json()['id']}/file")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")


def test_invalid_upload_rejected():
    pid = client.post("/api/projects", json={"name": "Bad upload"}).json()["id"]
    r = client.post(f"/api/projects/{pid}/documents", data={"kind": "fmea"},
                    files={"file": ("evil.pdf", b"MZ\x90\x00 not a pdf")})
    assert r.status_code == 415


def test_record_correction_is_tracked(demo):
    pid, run = demo
    docs = client.get(f"/api/projects/{pid}/documents").json()
    cp_doc = next(d for d in docs if d["kind"] == "control_plan")
    rec = next(r for r in client.get(f"/api/projects/{pid}/documents/{cp_doc['id']}/records").json()
               if r["record_id"] == "CP-030")
    r = client.patch(f"/api/projects/{pid}/records/{rec['id']}", json={"field": "frequency", "value": "100% (auto)"},
                     headers=H)
    assert r.status_code == 200 and r.json()["corrected_fields"] == ["frequency"]
    bad = client.patch(f"/api/projects/{pid}/records/{rec['id']}", json={"field": "source", "value": "x"})
    assert bad.status_code == 400
    events = client.get(f"/api/projects/{pid}/events").json()
    assert any(e["type"] == "record.corrected" and e["actor"] == "Test Engineer" for e in events)


def test_corrective_action_review_and_revalidation(demo):
    pid, run = demo
    findings = _findings(pid, run["id"])
    fid = findings["FM-003"]["finding"]["id"]

    # documented findings cannot get corrective actions
    ok_id = findings["FM-002"]["finding"]["id"]
    assert client.post(f"/api/projects/{pid}/findings/{ok_id}/actions").status_code == 400

    ca = client.post(f"/api/projects/{pid}/findings/{fid}/actions", headers=H)
    assert ca.status_code == 201, ca.text
    ca = ca.json()
    assert ca["status"] == "draft" and ca["provenance"]["provider"] == "local_rules"
    assert ca["validation"]["passed"] is True
    assert "acceptance criteria" in ca["current"]["proposed_improvement"]
    assert client.post(f"/api/projects/{pid}/findings/{fid}/actions").status_code == 409

    edited = dict(ca["current"], proposed_improvement=ca["current"]["proposed_improvement"] + " Torque 45 Nm.")
    r = client.patch(f"/api/projects/{pid}/actions/{ca['id']}", json=edited, headers=H).json()
    assert r["validation"]["unsupported_values"]  # engineer-added value flagged for confirmation
    assert client.post(f"/api/projects/{pid}/actions/{ca['id']}/decision",
                       json={"decision": "reject"}).status_code == 400  # comment required
    r = client.post(f"/api/projects/{pid}/actions/{ca['id']}/decision", json={"decision": "approve"}, headers=H).json()
    assert r["status"] == "approved"
    assert [h["action"] for h in r["history"]] == ["generated", "edited", "approved"]

    review = client.post(f"/api/projects/{pid}/findings/{fid}/review", json={"status": "confirmed"}, headers=H)
    assert review.json()["review_status"] == "confirmed"

    cp_doc = next(d for d in client.get(f"/api/projects/{pid}/documents").json() if d["kind"] == "control_plan")
    rev = client.post(f"/api/projects/{pid}/registry-revision", params={"revision_of": cp_doc["id"]})
    assert rev.status_code == 201 and rev.json()["revision"] == 2
    reval = client.post(f"/api/projects/{pid}/revalidations", headers=H, json={
        "baseline_run_id": run["id"], "revised_control_plan_document_id": rev.json()["id"]})
    assert reval.status_code == 201, reval.text
    report = reval.json()["report"]
    by_key = {c["fmea_key"]: c for c in report["comparisons"]}
    assert by_key["FM-003"]["status"] == "resolved"
    assert by_key["FM-003"]["before_class"] == "potentially_inadequate"
    assert set(by_key["FM-003"]["newly_documented"]) == {"acceptance_criteria", "reaction_plan"}
    assert by_key["FM-003"]["corrective_action_status"] == "approved"
    assert by_key["FM-005"]["status"] == "resolved"
    assert by_key["FM-001"]["status"] == "unchanged"  # ambiguous reaction plan not fixed in rev B
    assert by_key["FM-001"]["remaining_issues"]
    assert report["coverage_after_pct"] > report["coverage_before_pct"]
    changes = {c["key"]: c for c in report["record_changes"]}
    assert changes["CP-055"]["change"] == "added"
    assert set(changes["CP-030"]["fields_changed"]) == {"acceptance_criteria", "reaction_plan"}
    # original findings are preserved
    assert client.get(f"/api/projects/{pid}/audits/{run['id']}/findings").status_code == 200
    again = client.get(f"/api/projects/{pid}/audits/{reval.json()['run']['id']}/comparison").json()
    assert again["coverage_after_pct"] == report["coverage_after_pct"]
    history = client.get(f"/api/projects/{pid}/actions").json()[0]["history"]
    assert history[-1]["action"] == "revalidated"


def test_knowledge_graph_uses_only_real_relationships(demo):
    pid, run = demo
    g = client.get(f"/api/projects/{pid}/graph").json()
    nodes = {n["id"]: n for n in g["nodes"]}
    fm005 = next(n for n in g["nodes"] if n["type"] == "failure_mode" and n["key"] == "FM-005")
    assert fm005["gap"] is True
    assert not any(e["source"] == fm005["id"] and nodes[e["target"]]["type"] == "control" for e in g["edges"])
    assert g["stats"]["failure_modes_without_controls"] >= 1
    fm003 = next(n for n in g["nodes"] if n["type"] == "failure_mode" and n["key"] == "FM-003")
    focus = client.get(f"/api/projects/{pid}/graph", params={"focus": fm003["id"], "depth": 1}).json()
    types = {n["type"] for n in focus["nodes"]}
    assert {"failure_mode", "control", "cause", "evidence", "process_step", "component"} <= types
    assert len(focus["nodes"]) < len(g["nodes"])


def test_component_mapping_and_unmapped_state(demo):
    pid, _ = demo
    comps = {c["component_id"]: c for c in client.get(f"/api/projects/{pid}/components").json()["components"]}
    assert comps["BLT-410"]["mapping"]["mesh_name"] == "bracket_bolts"
    assert comps["BLT-410"]["mapping"]["status"] == "approved"
    assert comps["WSS-600"]["mapping"] is None  # deliberately unmapped in the demo
    r = client.put(f"/api/projects/{pid}/component-mappings", headers=H,
                   json={"component_id": "WSS-600", "mesh_name": "wheel_speed_sensor"}).json()
    assert r["status"] == "approved" and r["approved_by"] == "Test Engineer"
    model = client.get(f"/api/projects/{pid}/model/file")
    assert model.status_code == 200 and model.content.startswith(b"glTF")


def test_api_key_enforced_when_configured(monkeypatch):
    monkeypatch.setattr(get_settings(), "api_key", "s3cret")
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", headers={"X-API-Key": "s3cret"}).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_evaluation_endpoint_measures_real_runs():
    report = client.post("/api/evaluation/run").json()
    names = {s["name"] for s in report["sets"]}
    assert "Electric coolant pump (held-out set)" in names
    demo_set = next(s for s in report["sets"] if s["name"].startswith("Brake corner module (sample, rev A)"))
    systems = {s["mode"] + ":" + s["provider"]: s for s in demo_set["systems"]}
    assert "keyword_baseline:keyword" in systems and "hybrid:local_rules" in systems
    assert demo_set["extraction"]["fmea"]["field_accuracy"] == 1.0
    gd = systems["hybrid:local_rules"]["gap_detection"]
    assert gd["tp"] + gd["fn"] == 6  # six labelled gaps in the demo reference
    assert client.get("/api/evaluation/latest").json()["generated_at"] == report["generated_at"]
