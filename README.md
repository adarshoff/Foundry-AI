# Foundry AI 3.0: Manufacturing Quality Assurance & Visual Inspection Intelligence

**From engineering failure knowledge to measured visual inspection and continuous quality assurance.**

*Google Cloud AI Builder Cup · Track: Manufacturing (Intelligent Operations & Industrial Efficiency)*

Foundry is a generic, multi-project platform. Engineers upload their own FMEA and control-plan documents, in any
supported table layout, plus normal product images. Foundry then:

1. **Audits risk-to-control coverage.** It finds failure modes whose prevention/detection controls are missing,
   ambiguous or incomplete, with evidence linked to the source rows.
2. **Turns camera-inspectable failure modes into synthetic defect data.** Defect specifications and approved image
   regions drive targeted defect generation on the engineer's own normal images, followed by a quality gate.
3. **Trains and measures inspection models on held-out *real* defects,** and feeds the measured detection
   performance back to the failure modes and to corrective actions, which are revalidated against revised
   documents.

The multi-agent layer runs on **Google's Agent Development Kit (ADK 2.12)** with Gemini on Vertex AI. Agents
propose and interpret through validated tools; deterministic services compute metrics and decide classifications.

> Foundry is decision support. It does not certify process capability, product safety or the physical
> effectiveness of any control. Synthetic datasets and inspection models are experimental. All corrective actions,
> defect specifications and document changes require engineer approval.

---


**Live demo:** https://foundry-ai-965593940167.us-central1.run.app (public; AI and image-generation requests are rate-limited)

## Measured results

### Visual inspection: does FMEA-guided synthetic data help on real defects?

The benchmark project is **MVTec AD *capsule*** (real photographs, CC BY-NC-SA 4.0; downloaded separately, not
redistributed):
* **Training:** 175 normal images (generation sources), with 44 validation normals used only for thresholds.
* **Held-out test:** 109 real defects and 23 normals, never used for generation, training or thresholds.
* **Benchmark documents:** the FMEA and control plan are written for this product and go through the normal
  pipeline. Real defect labels map to FMEA failure modes CAP-01 to CAP-05.
* **Synthetic defects:** made by the **local procedural generator**. The run predates live GCP access; a benchmark
  run with the Gemini Image generator is pending.
* **Runs:** 3 seeds, 25 epochs, one synthetic sample per training image. The threshold is the 0.95 quantile of
  validation-normal scores, the same rule for every model.

Mean ± SD across seeds. Source: `data/evaluation/vision_results/mvtec_capsule_20261017T120322Z.md`, produced by
`backend/scripts/run_vision_benchmark.py`.

| Approach | Image AUROC | Pixel AUROC | Recall @thr | False-reject rate | Missed (of 109) |
|---|---|---|---|---|---|
| **A** Normal-only (PatchCore) | **98.1 ± 0.2** | **98.8 ± 0.0** | 81.3 ± 0.5 | **1.5 ± 2.5** | 20.3 |
| B Random synthetic: classifier only | 72.0 ± 3.2 | 86.5 ± 1.1 | 21.7 ± 4.6 | 1.5 ± 2.5 | 85.3 |
| B2 FMEA types, random location: classifier only | 68.5 ± 1.3 | 84.2 ± 5.0 | 12.2 ± 3.8 | 0.0 | 95.7 |
| C FMEA-guided: classifier only | 71.8 ± 0.3 | 90.9 ± 1.4 | 33.0 ± 2.4 | 7.2 ± 9.0 | 73.0 |
| B Random synthetic: adapted PatchCore | 96.7 ± 1.2 | 98.5 ± 0.2 | 71.6 ± 4.9 | 0.0 | 31.0 |
| B2 FMEA types, random location: adapted PatchCore | 96.4 ± 1.6 | 98.3 ± 0.3 | 63.0 ± 8.3 | 0.0 | 40.3 |
| **C** FMEA-guided: adapted PatchCore | 97.6 ± 1.2 | **98.8 ± 0.1** | **82.3 ± 3.2** | 4.3 ± 4.3 | **19.3** |

Recall per FMEA failure mode (real defects, about 20 per mode):

| Approach | CAP-01 crack | CAP-02 imprint | CAP-03 poke | CAP-04 scratch | CAP-05 squeeze |
|---|---|---|---|---|---|
| A Normal-only | 79.7 | 78.8 | 88.9 | **62.3** | **100.0** |
| C FMEA-guided, adapted | **85.5** | **87.9** | 88.9 | 55.1 | 96.7 |
| B Random synthetic, adapted | 81.2 | 57.6 | 81.0 | 46.4 | 95.0 |

**What the evidence supports:**
* **FMEA-guided beats random synthetic generation.** In paired comparisons, C beats B in every seed:
  * recall: +16.5, +3.7, +11.9 points (adapted variant);
  * threshold-free image AUROC: +0.8 to +1.1 points.
  C also beats B on recall with the classifier-only variant in every seed.
* **Location knowledge accounts for most of that gain.** C beats the same defect types placed at random
  locations (B2) on recall in every seed: +27.5, +7.3, +22.9 points.
* **FMEA guidance did *not* beat the normal-only detector overall.**
  * recall vs A: +0.9, −2.7, +4.6 points across seeds;
  * AUROC slightly lower on average;
  * false-reject rate higher (4.3 % vs 1.5 %).
  Gains concentrate on the failure modes whose appearance the specs describe best (imprint +9.1, crack +5.8).
  Scratch (−7.2) and squeeze (−3.3) are worse.
* **Classifiers trained only on synthetic defects do not generalise to real defects** (AUROC 69–72 %).

**Caveats:**
* The "adapted PatchCore" variant (normal-model score fused with the synthetic-defect classifier, equal weights,
  standardised on validation normals) was added **after** a smoke run on the same test set showed that
  classifier-only models fail. Both variants are reported; the design change is documented in
  [docs/VISION_METHOD.md](docs/VISION_METHOD.md).
* Defects come from the procedural generator, not the Gemini Image generator.
* About 20 real defects per category gives wide intervals: a single-model recall CI is about ±8 points.
* The regions and the label → failure-mode mapping were configured by the developers.
* There are no real door-handle defect images, so the door-handle sample's real-defect validation is
  **incomplete**.

### Risk-coverage audit: Google ADK agents with live Gemini

The **ADK Workflow 1 agents run live on Gemini 2.5 Flash (Vertex AI)**, compared with the deterministic
rules-only path on the same documents. Agent numbers: `data/evaluation/agent_results/latest.json`
(`POST /api/agents/evaluate`). Rules-only numbers: `backend/scripts/evaluate.py`. Extraction field accuracy is
100 % on every set.

| Reference set | Agents (live Gemini) 4-class accuracy | Rules only | Agents: gap precision / recall |
|---|---|---|---|
| Brake corner (AIAG-4), rev A | **100 %** | 88.9 % | 100 % / 100 % |
| Brake corner, rev B | **100 %** | 88.9 % | 100 % / 100 % |
| Coolant pump, **held-out** (FMEA as PDF, CP as Excel) | **85.7 %** | 57.1 % | 100 % / 87.5 % |
| Door handle (AIAG-VDA + AIAG grouped headers), rev A | 87.5 % | 87.5 % | 100 % / 100 % |
| Door handle, rev B | 100 % | 100 % | 100 % / 100 % |

**Tool use (all sets):**
* 0 tool-order violations;
* 97–100 % of agent quotes verified against the source;
* every failure mode judged within 1 review round;
* 1–2 tool calls per run rejected by validation, and recorded.

**Caveats:**
* **Variance.** The first live run at default temperature scored 75 % on door handle rev A, and a re-run 37.5 %.
  The agents now run at temperature 0.
* **A prompt change after development data.** After inspecting door-handle errors, the relation judge gained a
  generic rule: a general visual check is at most *partial* coverage of a specific failure mode. The **held-out**
  coolant-pump result was 85.7 % both before and after the change.
* **Weakness:** control-link precision is low on the door-handle sets (about 47 %). The agent links extra, loosely
  related controls, although the final classifications are correct.
* Only the coolant-pump set is held out; the others were used during development.

### Large documents: 1,000 failure modes on Cloud Run

The test set is a generated PFMEA with 1,000 failure modes (58-page PDF) and a control plan with 867 items
(42-page PDF), with labels by construction. Generator: `backend/scripts/generate_large_docs.py`. It was run through
the deployed service: upload, extraction, then ADK Workflow 1 on Gemini 2.5 Flash
(`data/evaluation/scale_cloud_report.json`).

| Step | Result |
|---|---|
| Extraction (both PDFs) | 42 s; 1,000 + 867 records |
| Agent analysis, 1,000 failure modes | **27 min**, 16 parallel agent conversations |
| Judged by Gemini (no rules fallback) | 1,000 / 1,000 |
| Documented vs. gap agreement with the labels | **96.8 %** (968 / 1,000) |
| Model calls / tool calls / rejected by validation | 6,294 / 14,163 / 151 |

**How it scales:**
* The per-failure-mode agents run as short parallel ADK conversations over batches of 4–10 failure modes, so a
  conversation does not grow with the document.
* Tool calls are stored in chunks, and the UI shows live progress.
* Before these changes, candidate matching alone took 9.7 minutes on this set; it now takes 15 seconds.

**The limit is Gemini quota.** 62 of 250 relation-judge batches hit `RESOURCE_EXHAUSTED` and were judged in
the next review rounds. A higher Vertex AI quota would shorten the 27 minutes.

**Caveats:**
* These are synthetic documents, with templated wording that is more regular than a real FMEA.
* Agreement is binary (documented vs. gap), not the 4-class accuracy above.

---

## Architecture

```
React + TypeScript (Vite, Tailwind, TanStack Query, React Flow, React Three Fiber, Recharts)
   │  /api
FastAPI (Cloud Run) ── background jobs (document processing, generation, training, evaluation, agent runs)
   ├─ Engine A  parsing → schema mapping (rules · template memory · ADK agent · engineer) → extraction
   │            → ADK Workflow: coverage relations + explanations → deterministic classification → findings
   │            → corrective actions → revalidation
   ├─ Engine B  images · approved regions · defect specs → generation (Gemini Image | procedural) → quality gate
   │            → dataset versions (leakage checks) → models (PatchCore / classifier / adapted)
   │            → real-defect evaluation → per-failure-mode feedback → corrective actions
   ├─ ADK layer google.adk.workflow.Workflow + LlmAgents with validated FunctionTools, persisted AgentRuns
   └─ State     Firestore (Cloud Run) | SQLite (local) · private Cloud Storage bucket | local disk
```

* **Generic by design.**
  * Samples (`data/samples/<id>/`) and benchmarks (`data/benchmarks/<id>/`) are registry folders loaded
    through the public upload pipeline.
  * No product, template or dataset is referenced in platform code.
  * Verified on four document-schema families, including an unfamiliar German template that goes through
    engineer review and template memory.
* **ADK agents** on `google.adk.workflow.Workflow` (ADK 2.12). See [docs/ADK_MIGRATION.md](docs/ADK_MIGRATION.md).

  | Workflow | Agents | Human gate |
  |---|---|---|
  | W1 documents → findings | schema_mapper, inspectability_assessor, relation_judge (bounded loop), finding_explainer | unreviewed column mapping |
  | W3 defect specification | defect_spec_agent | specs stay draft until approved |
  | W4 plausibility review | plausibility_reviewer (sees source, generated and region images) | Stage C engineer review |
  | W5 performance feedback | performance_interpreter (grounded on measured metrics) | engineer review of the feedback |
  | W6 corrective action | corrective_action_agent (validated drafts, bounded retries) | engineer approval |

  * Live-model failures rerun deterministically, with the reason recorded.
  * Revalidation re-runs W1 on the revised control plan.
* **Traceability.** Every artefact carries the FMEA record id. The knowledge graph links:
  * failure mode → control → evidence → corrective action;
  * failure mode → defect spec → dataset → model → real-defect result.

## Status

| Capability | Status |
|---|---|
| Upload & extraction of user templates (PDF/Excel, grouped headers, engineer mapping review, template memory) | ✅ tested |
| Risk-to-control coverage audit, evidence links, corrective actions, revalidation | ✅ tested |
| Google ADK Workflows W1, W3, W4, W5, W6 with tool validation, human gates, bounded loops, persisted runs | ✅ tested (scripted model); **W1 measured live on Gemini** (above) |
| Visual inspectability, approved regions, defect specs | ✅ tested |
| Synthetic generation: local procedural adapter | ✅ tested and measured |
| Synthetic generation: Gemini Image adapter (`gemini-3.1-flash-image`) | ✅ verified live: plausible hairline crack, edit composited into the approved region; benchmark run with it pending |
| Synthetic generation: Imagen inpainting adapter | ⚪ kept for projects with Imagen access: `edit_image` is deprecated and Imagen capability models were unavailable |
| Quality gate (structural, Gemini screening, engineer / documented policy) | ✅ (Gemini screening tested with a scripted client) |
| Dataset versions with leakage checks; training; real-defect evaluation; feedback → corrective action | ✅ tested and measured |
| Inspection workspace (real-time inference, heatmap, human decision, draft NCR) | ✅ tested |
| Knowledge graph, 3D viewer with approved mappings | ✅ |
| Cloud Run deployment | ✅ **deployed** via Cloud Build + Artifact Registry; public demo with spend caps (docs/LIMITATIONS.md) |
| Cloud Storage (private bucket, public access prevention enforced) | ✅ live; documents, images, models, benchmark data |
| Firestore persistence | ✅ live; opt-in integration tests pass against real Firestore + GCS |

## Quick start

```bash
cd backend && python -m venv .venv && .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/fetch_benchmark_data.py capsule                     # optional: real-defect benchmark data
python -m uvicorn app.main:app --port 8000
cd ../frontend && npm install && npm run dev                       # http://localhost:5173
```

Load a sample or the benchmark from the Projects page, or create a project and upload your own documents and
images. Google Cloud is enabled with Application Default Credentials and these settings (see `.env.example`):
`FOUNDRY_GCP_PROJECT` (a project with billing), `FOUNDRY_IMAGE_PROVIDER=gemini_image`, and optionally
`FOUNDRY_DATABASE_BACKEND=firestore`, `FOUNDRY_STORAGE_BACKEND=gcs` and `FOUNDRY_GCS_BUCKET`. Deploy with
`deploy/cloudrun.sh`, which sets all of these on Cloud Run.

Reproduce the measurements:

```bash
cd backend
python -m pytest -q                                      # 104 tests
python scripts/evaluate.py                               # audit / extraction metrics
python scripts/run_vision_benchmark.py --seeds 0 1 2     # visual inspection benchmark (about 55 min on CPU)
```

## Documentation

[Plan & audit](docs/FOUNDRY_3_PLAN.md) · [Vision method](docs/VISION_METHOD.md) ·
[ADK migration](docs/ADK_MIGRATION.md) · [Architecture (2.0 core)](docs/ARCHITECTURE.md) ·
[Demo guide](docs/DEMO_GUIDE.md) · [Limitations](docs/LIMITATIONS.md)
