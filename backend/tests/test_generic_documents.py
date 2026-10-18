"""Generic, user-uploaded document processing across different template schemas.

Covers: AIAG-VDA grouped headers, AIAG control-plan grouped headers, a non-standard (German) template that must
go through engineer review, template memory, stable record ids on re-extraction, Gemini mapping confidence,
asynchronous processing jobs, visual-inspectability assessment and the sample/benchmark registry separation.
"""

from __future__ import annotations

import io

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.jobs import JobRunner, set_runner, wait_for
from app.llm import LLMError
from app.main import app
from app.schemas import Document, DocumentKind, FMEARecord
from app.services.extraction import extract_document, map_header
from app.services.parsing import combine_header_rows
from app.services.visual import local_assessment
from conftest import DOOR, FakeGemini, fm

client = TestClient(app)
H = {"X-User": "Quality Engineer"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

GERMAN_HEADERS = ["Lfd. Nr.", "Prozessschritt", "Bauteil", "Fehlerart", "Fehlerfolge", "B", "Fehlerursache", "A",
                  "Vermeidungsmassnahme", "Entdeckungsmassnahme", "E"]
GERMAN_ROWS = [
    ["G-1", "OP20 Spritzgiessen", "MJ-110", "Riss am Befestigungsdom", "Griff bricht ab", 9, "Eigenspannung", 4,
     "Fuellsimulation", "Sichtpruefung", 6],
    ["G-2", "OP30 Kuehlen", "GR-120", "Verzug der Grifffläche", "Spaltmass", 6, "Kuehlzeit zu kurz", 4,
     "Kuehlzeit im Prozessblatt", "Ebenheitspruefung", 5],
]
GERMAN_DECISIONS = {0: "record_id", 1: "process_step", 2: "component_id", 3: "failure_mode", 4: "failure_effect",
                    5: "severity", 6: "potential_cause", 7: "occurrence", 8: "prevention_controls",
                    9: "detection_controls", 10: "detection"}


def _xlsx(rows: list[list], title: str | None = "Company FMEA template") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "FMEA"
    if title:
        ws.append([title])
        ws.append([])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _doc(kind: DocumentKind, name: str = "x.xlsx") -> Document:
    return Document(project_id="p", kind=kind, filename=name, content_type="", size_bytes=0, sha256="", storage_uri="")


def _project(name: str = "Generic upload") -> str:
    return client.post("/api/projects", json={"name": name}, headers=H).json()["id"]


def _upload(pid: str, data: bytes, name: str, kind: str, mime: str = XLSX, **form) -> dict:
    r = client.post(f"/api/projects/{pid}/documents", files={"file": (name, data, mime)},
                    data={"kind": kind, **form}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Header interpretation
# ---------------------------------------------------------------------------


def test_grouped_headers_are_combined_with_their_group():
    group = ["No.", "Characteristics", None, None, "Methods", None, "Reaction Plan"]
    sub = [None, "No.", "Product", "Process", "Sample Size", "Sample Freq.", None]
    combined = combine_header_rows(group, sub, carry_forward=True)
    assert combined == ["No.", "Characteristics › No.", "Characteristics › Product", "Characteristics › Process",
                        "Methods › Sample Size", "Methods › Sample Freq.", "Reaction Plan"]
    cp = DocumentKind.control_plan
    assert map_header("Characteristics › No.", cp) == "record_id"  # identifier: sub-header alone
    assert map_header("Characteristics › Process", cp) == "characteristic"  # needs the group context
    assert map_header("Methods › Evaluation / Measurement Technique", cp) == "inspection_type"
    assert map_header("Specia l Char. Class", cp) is not None and map_header("Specia l Char. Class", cp) != \
        "acceptance_criteria"  # PDF word-split must not turn "Special" into "spec"
    f = DocumentKind.fmea
    assert map_header("Current Controls › Detection", f) == "detection_controls"
    assert map_header("Risk Evaluation › D", f) == "detection"
    assert map_header("Failure Analysis (Step 4) › Failure Cause (FC)", f) == "potential_cause"
    assert map_header("Optimization (Step 6) › Prevention Action", f) == "recommended_actions"


def test_aiag_vda_fmea_with_grouped_header_extracts_all_fields():
    data = (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes()
    records, summary, cols = extract_document(_doc(DocumentKind.fmea), data, "xlsx", None)
    assert not summary.needs_review and len(records) == 8
    dh01 = next(r for r in records if r.record_id == "DH-01")
    assert dh01.failure_mode == "Crack at the thin mounting joint near the handle base"
    assert (dh01.severity, dh01.occurrence, dh01.detection) == (9, 4, 6)
    assert dh01.product_id.startswith("Door handle DH-2210")
    assert dh01.detection_controls == "Visual inspection by operator"
    assert dh01.source.sheet == "PFMEA (AIAG-VDA)" and dh01.source.row == 6  # data starts below the 2-row header
    ignored = {c.header for c in cols if c.status == "ignored"}
    assert {"Process Work Element", "AP"} <= {h.split(" › ")[-1] for h in ignored}


def test_aiag_control_plan_pdf_with_grouped_header():
    data = (DOOR / "ControlPlan_DoorHandle_DH2210_RevA.pdf").read_bytes()
    records, summary, _ = extract_document(_doc(DocumentKind.control_plan, "cp.pdf"), data, "pdf", None)
    assert not summary.needs_review, summary.review_reasons
    c03 = next(r for r in records if r.record_id == "C-03")
    assert c03.process_step == "20; Injection moulding"  # number + name columns joined
    assert c03.frequency == "5 parts; every hour"
    assert c03.inspection_type == "Visual comparison with boundary sample BS-02"
    assert c03.component_id is None and c03.responsible_role is None  # not in this template: never invented


def test_unfamiliar_template_falls_back_to_structural_header_and_review():
    data = _xlsx([GERMAN_HEADERS] + GERMAN_ROWS)
    records, summary, cols = extract_document(_doc(DocumentKind.fmea), data, "xlsx", None)
    assert records == []  # nothing guessed
    assert summary.needs_review
    review = [c for c in cols if c.status == "needs_review"]
    assert len(review) == len(GERMAN_HEADERS)
    assert review[3].header == "Fehlerart" and review[3].samples[0] == "Riss am Befestigungsdom"


def test_gemini_mapping_confidence_gates_acceptance():
    data = _xlsx([GERMAN_HEADERS] + GERMAN_ROWS)

    def propose(prompt):
        assert "<untrusted_document_data" in prompt
        confident = {h: (GERMAN_DECISIONS[i], 0.92) for i, h in enumerate(GERMAN_HEADERS)}
        confident["Fehlerfolge"] = ("failure_effect", 0.55)  # ambiguous -> must stay for review
        return {"mappings": [{"header": h, "field": f, "confidence": c, "reason": "terminology"}
                             for h, (f, c) in confident.items()]
                + [{"header": "Invented", "field": "severity", "confidence": 1.0, "reason": "hallucinated"}]}

    fake = FakeGemini({"header_mapping": propose})
    records, summary, cols = extract_document(_doc(DocumentKind.fmea), data, "xlsx", fake)  # type: ignore[arg-type]
    by_header = {c.header: c for c in cols}
    assert by_header["Fehlerart"].status == "accepted" and by_header["Fehlerart"].method == "gemini"
    assert by_header["Fehlerfolge"].status == "needs_review" and by_header["Fehlerfolge"].field == "failure_effect"
    assert "Invented" not in by_header
    assert len(records) == 2 and records[0].failure_mode == "Riss am Befestigungsdom"
    assert records[0].failure_effect is None  # low-confidence column not applied
    assert summary.needs_review and summary.provenance.provider == "gemini"


def test_gemini_failure_leaves_columns_for_review_with_reason():
    data = _xlsx([GERMAN_HEADERS] + GERMAN_ROWS)
    fake = FakeGemini({"header_mapping": LLMError("quota exceeded")})
    records, summary, cols = extract_document(_doc(DocumentKind.fmea), data, "xlsx", fake)  # type: ignore[arg-type]
    assert records == [] and summary.needs_review
    assert all("Gemini mapping failed" in c.reason for c in cols if c.status == "needs_review")
    assert summary.provenance.fallback_reason and "quota" in summary.provenance.fallback_reason


# ---------------------------------------------------------------------------
# Engineer review workflow through the API
# ---------------------------------------------------------------------------


def test_nonstandard_template_review_reextract_and_template_memory():
    pid = _project()
    doc = _upload(pid, _xlsx([GERMAN_HEADERS] + GERMAN_ROWS), "Firmen_FMEA.xlsx", "fmea")
    assert doc["status"] == "mapping_review" and doc["job_id"]
    job = client.get(f"/api/projects/{pid}/jobs/{doc['job_id']}").json()
    assert job["status"] == "succeeded" and job["result"]["records"] == 0

    mapping = client.get(f"/api/projects/{pid}/documents/{doc['id']}/schema-mapping").json()
    assert "failure_mode" in mapping["allowed_fields"]
    table = mapping["columns"][0]["table"]
    bad = client.put(f"/api/projects/{pid}/documents/{doc['id']}/schema-mapping", headers=H,
                     json={"decisions": [{"table": table, "column": 0, "field": "not_a_field"}]})
    assert bad.status_code == 400

    decisions = [{"table": table, "column": i, "field": f} for i, f in GERMAN_DECISIONS.items()]
    r = client.put(f"/api/projects/{pid}/documents/{doc['id']}/schema-mapping", headers=H,
                   json={"decisions": decisions})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "extracted" and r.json()["mapping_confirmed_by"] == "Quality Engineer"
    records = client.get(f"/api/projects/{pid}/documents/{doc['id']}/records").json()
    assert [x["record_id"] for x in records] == ["G-1", "G-2"]
    assert records[0]["severity"] == 9 and records[0]["extraction_method"] == "table_engineer_mapping"
    assert records[0]["source"]["row"] == 4  # verbatim source location preserved

    # The next upload of the same template in this project is interpreted from template memory.
    again = _upload(pid, _xlsx([GERMAN_HEADERS] + GERMAN_ROWS[:1]), "Firmen_FMEA_RevB.xlsx", "fmea")
    assert again["status"] == "extracted"
    cols = client.get(f"/api/projects/{pid}/documents/{again['id']}/schema-mapping").json()["columns"]
    assert {c["method"] for c in cols} == {"template_memory"}
    # ...but not in another project (memory is project-scoped).
    other = _upload(_project("Other"), _xlsx([GERMAN_HEADERS] + GERMAN_ROWS), "Firmen_FMEA.xlsx", "fmea")
    assert other["status"] == "mapping_review"


def test_reextraction_keeps_record_ids_and_engineer_corrections():
    pid = _project()
    doc = _upload(pid, (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes(), "pfmea.xlsx", "fmea")
    assert doc["status"] == "extracted"
    before = {r["record_id"]: r for r in client.get(f"/api/projects/{pid}/documents/{doc['id']}/records").json()}
    rec = before["DH-04"]
    client.patch(f"/api/projects/{pid}/records/{rec['id']}", json={"field": "occurrence", "value": "6"}, headers=H)
    table = client.get(f"/api/projects/{pid}/documents/{doc['id']}/schema-mapping").json()["columns"][0]["table"]
    r = client.put(f"/api/projects/{pid}/documents/{doc['id']}/schema-mapping", headers=H, json={"decisions": [
        {"table": table, "column": 14, "field": None}]})  # engineer drops the "Prevention Action" column
    assert r.status_code == 200
    after = {r["record_id"]: r for r in client.get(f"/api/projects/{pid}/documents/{doc['id']}/records").json()}
    assert {k: v["id"] for k, v in after.items()} == {k: v["id"] for k, v in before.items()}
    assert after["DH-04"]["occurrence"] == 6 and "occurrence" in after["DH-04"]["corrected_fields"]
    assert after["DH-01"]["recommended_actions"] == "Evaluate a dedicated crack inspection of the mounting joint"


def test_audit_on_unreviewed_mapping_carries_warning():
    pid = _project()
    data = _xlsx([["Process Step", "Failure Mode", "Severity", "Fehlerursache"],
                  ["OP10", "Burr on edge", 5, "Worn tool"]])
    f = _upload(pid, data, "f.xlsx", "fmea")
    assert f["status"] == "mapping_review"  # one unknown column, records still extracted from the others
    cp = _upload(pid, (DOOR / "ControlPlan_DoorHandle_DH2210_RevA.pdf").read_bytes(), "cp.pdf", "control_plan",
                 mime="application/pdf")
    run = client.post(f"/api/projects/{pid}/audits", headers=H,
                      json={"fmea_document_id": f["id"], "control_plan_document_id": cp["id"]}).json()
    assert any("not been reviewed" in w for w in run["warnings"])


def test_background_runner_reports_progress_until_done(isolated):
    set_runner(JobRunner("thread", max_workers=1))
    pid = _project()
    doc = _upload(pid, (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes(), "pfmea.xlsx", "fmea")
    assert doc["status"] in ("processing", "extracted")  # returned immediately, processed in the background
    [job] = wait_for(isolated, [doc["job_id"]], timeout_s=60)
    assert job.status == "succeeded" and job.progress == 1.0 and job.started_at and job.finished_at
    assert client.get(f"/api/projects/{pid}/documents/{doc['id']}").json()["status"] == "extracted"
    assert client.get(f"/api/projects/{pid}/jobs", params={"active": True}).json() == []


def test_corrupt_content_fails_document_not_server():
    pid = _project()
    doc = _upload(pid, b"%PDF-1.4 not really a pdf", "broken.pdf", "control_plan", mime="application/pdf")
    assert doc["status"] == "failed" and doc["error"]
    assert client.get(f"/api/projects/{pid}/jobs/{doc['job_id']}").json()["status"] == "succeeded"


# ---------------------------------------------------------------------------
# Visual inspectability
# ---------------------------------------------------------------------------


def test_local_visual_assessment_categories_and_location():
    crack = local_assessment(fm(failure_mode="Crack at the thin mounting joint near the handle base"))
    assert crack.camera_inspectable == "yes" and crack.defect_category == "crack"
    assert crack.location_text == "at the thin mounting joint near the handle base"
    assert crack.provenance.provider == "local_rules" and crack.status == "proposed"
    torque = local_assessment(fm(failure_mode="Incorrect bolt torque"))
    assert torque.camera_inspectable == "no" and torque.defect_category is None
    unclear = local_assessment(fm(failure_mode="Return spring not engaged in pivot boss"))
    assert unclear.camera_inspectable == "uncertain"
    stated = local_assessment(fm(failure_mode="Burn marks", defect_location="Gate zone G1"))
    assert stated.location_text == "Gate zone G1"  # the document's own location wins


def test_gemini_visual_assessment_quotes_are_verified():
    from app.services.visual import assess_records

    a = fm(id="fm_a", failure_mode="Burn marks near the injection gate")
    b = fm(id="fm_b", failure_mode="Short shot at the end cap clip")

    def respond(prompt):
        return {"assessments": [
            {"id": "F1", "camera_inspectable": "yes", "defect_category": "discoloration",
             "location_quote": "near the injection gate", "evidence_quote": "Burn marks", "basis": "visible"},
            {"id": "F2", "camera_inspectable": "yes", "defect_category": "missing_material",
             "location_quote": "on the hidden rib", "evidence_quote": "invented quote", "basis": "visible"},
            {"id": "F9", "camera_inspectable": "yes", "defect_category": "crack", "location_quote": "",
             "evidence_quote": "x", "basis": "hallucinated id"},
        ]}

    out = {x.fmea_record_id: x for x in assess_records([a, b], FakeGemini({"visual_assessment": respond}))}
    assert len(out) == 2
    assert out["fm_a"].camera_inspectable == "yes" and out["fm_a"].location_text == "near the injection gate"
    assert out["fm_a"].provenance.provider == "gemini" and out["fm_a"].evidence_verified
    assert out["fm_b"].camera_inspectable == "uncertain"  # unverified evidence downgraded
    assert out["fm_b"].location_text is None  # location not in the record: dropped, never invented


def test_door_handle_sample_end_to_end_and_assessment_review():
    r = client.post("/api/samples/door_handle/load", headers=H)
    assert r.status_code == 201, r.text
    project = r.json()
    assert project["kind"] == "sample" and project["source_id"] == "door_handle"
    pid = project["id"]
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert [d["status"] for d in docs] == ["extracted", "extracted"]
    run = client.get(f"/api/projects/{pid}/audits").json()[0]
    findings = {v["fmea"]["record_id"]: v["finding"]
                for v in client.get(f"/api/projects/{pid}/audits/{run['id']}/findings").json()}
    assert findings["DH-01"]["classification"] == "requires_review"  # only a general visual check exists
    assert findings["DH-01"]["risk"]["high_priority"]  # severity 9
    assert findings["DH-02"]["classification"] == "documented_coverage"

    assessments = {a["fmea_key"]: a for a in client.get(f"/api/projects/{pid}/visual-assessments").json()}
    assert assessments["DH-01"]["camera_inspectable"] == "yes"
    assert assessments["DH-01"]["defect_category"] == "crack"
    assert assessments["DH-06"]["camera_inspectable"] == "no"  # resin moisture
    # Same failure-mode identifier links the audit finding and the visual assessment.
    assert assessments["DH-01"]["fmea_record_id"] == findings["DH-01"]["fmea_record_id"]

    aid = assessments["DH-01"]["id"]
    bad = client.post(f"/api/projects/{pid}/visual-assessments/{aid}/review", headers=H,
                      json={"decision": "approve", "defect_category": "banana"})
    assert bad.status_code == 400
    ok = client.post(f"/api/projects/{pid}/visual-assessments/{aid}/review", headers=H,
                     json={"decision": "approve", "location_text": "Mounting joint zone Z1 (handle base)"}).json()
    assert ok["status"] == "approved" and ok["reviewed_by"] == "Quality Engineer"
    summary = client.get(f"/api/projects/{pid}/summary").json()
    assert summary["visual"]["approved"] == 1 and summary["visual"]["yes"] >= 4

    # Bundled revision B is uploaded through the same pipeline and closes the crack-location gap.
    cp = next(d for d in docs if d["kind"] == "control_plan")
    rev = client.post(f"/api/projects/{pid}/registry-revision", params={"revision_of": cp["id"]}, headers=H)
    assert rev.status_code == 201 and rev.json()["revision"] == 2
    reval = client.post(f"/api/projects/{pid}/revalidations", headers=H, json={
        "baseline_run_id": run["id"], "revised_control_plan_document_id": rev.json()["id"]}).json()
    by_key = {c["fmea_key"]: c for c in reval["report"]["comparisons"]}
    assert by_key["DH-01"]["status"] == "resolved" and by_key["DH-01"]["after_class"] == "documented_coverage"
    # Re-extraction of the FMEA did not happen, so the reviewed assessment is untouched.
    assert client.get(f"/api/projects/{pid}/visual-assessments").json()[0]["fmea_key"]


def test_registry_separation():
    samples = {s["id"]: s for s in client.get("/api/samples").json()}
    assert {"door_handle", "brake_corner_module"} <= set(samples)
    assert all(s["kind"] == "sample" for s in samples.values())
    import pytest
    from fastapi import HTTPException

    from app.services.samples import get_manifest

    for evil in ("../door_handle", "..\benchmarks", "/etc"):
        with pytest.raises(HTTPException):
            get_manifest("sample", evil)  # registry ids cannot escape the registry folder
    assert client.post("/api/samples/unknown/load", headers=H).status_code == 404
    pid = _project()
    user_doc = _upload(pid, (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes(), "f.xlsx", "fmea")
    r = client.post(f"/api/projects/{pid}/registry-revision", params={"revision_of": user_doc["id"]}, headers=H)
    assert r.status_code == 400  # user projects never receive bundled sample files
    assert client.get(f"/api/projects/{pid}").json()["kind"] == "user"


def test_fmea_record_supports_new_fields():
    rec = FMEARecord(project_id="p", document_id="d", failure_mode="x", defect_type="crack",
                     defect_location="joint", product_id="P1", source=fm().source)
    assert rec.defect_type == "crack" and rec.product_id == "P1"


def test_wrapped_identifier_cells_are_rejoined():
    from app.services.parsing import join_wrapped_identifier as j

    assert j("PF-000\n1") == "PF-0001" and j("BRG-\n210") == "BRG-210" and j("HL-HS\nG") == "HL-HSG"
    for untouched in ("OP20\nInjection", "40\n50", "Max gap\n0.3 mm", "OP\n20", "Visual\ninspection"):
        assert j(untouched) == untouched


def test_parse_cache_returns_independent_copies():
    from app.schemas import DocumentKind
    from app.services.extraction import header_scorer
    from app.services.parsing import parse_document

    data = (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes()
    a = parse_document(data, "xlsx", header_scorer(DocumentKind.fmea))
    a.tables[0].rows.clear()
    b = parse_document(data, "xlsx", header_scorer(DocumentKind.fmea))
    assert b.tables[0].rows, "a caller's mutation must not leak into the cache"


def test_document_type_is_detected_and_contradicting_choice_refused():
    pid = _project("Type detection")
    fmea = (DOOR / "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx").read_bytes()
    cp = (DOOR / "ControlPlan_DoorHandle_DH2210_RevA.pdf").read_bytes()
    assert _upload(pid, fmea, "fmea.xlsx", "auto")["kind"] == "fmea"
    assert _upload(pid, cp, "cp.pdf", "auto", mime="application/pdf")["kind"] == "control_plan"
    r = client.post(f"/api/projects/{pid}/documents", files={"file": ("cp.pdf", cp, "application/pdf")},
                    data={"kind": "fmea"}, headers=H)
    assert r.status_code == 422 and "looks like a control plan" in r.json()["detail"]
    r = client.post(f"/api/projects/{pid}/documents", files={"file": ("f.xlsx", fmea, XLSX)}, headers=H)
    assert r.status_code == 201 and r.json()["kind"] == "fmea"  # kind omitted = auto


def test_unrecognised_headers_need_an_explicit_type():
    pid = _project("Unknown template")
    data = _xlsx([["Nr.", "Prozessschritt", "Fehlerart", "Bewertung"], ["1", "OP10", "Riss", "7"]])
    r = client.post(f"/api/projects/{pid}/documents", files={"file": ("x.xlsx", data, XLSX)},
                    data={"kind": "auto"}, headers=H)
    assert r.status_code == 422 and "Choose the document type" in r.json()["detail"]
    assert _upload(pid, data, "x.xlsx", "fmea")["kind"] == "fmea"  # an explicit type is accepted
