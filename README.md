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

## Measured results

### Visual inspection: does FMEA-guided synthetic data help on real defects?

The benchmark project is **MVTec AD *capsule*** (real photographs, CC BY-NC-SA 4.0; downloaded separately, not
redistributed):
* **Training:** 175 normal images (generation sources), with 44 validation normals used only for thresholds.
* **Held-out test:** 109 real defects and 23 normals, never used for generation, training or thresholds.
* **Benchmark documents:** the FMEA and control plan are written for this product and go through the normal
  pipeline. Real defect labels map to FMEA failure modes CAP-01 to CAP-05.
* **Synthetic defects:** made by the **local procedural generator**, because Imagen could not be run without
  billing.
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
* Defects come from a procedural generator, not Imagen.
* About 20 real defects per category gives wide intervals: a single-model recall CI is about ±8 points.
* The regions and the label → failure-mode mapping were configured by the developers.
* There are no real door-handle defect images, so the door-handle sample's real-defect validation is
  **incomplete**.

### Risk-coverage audit and extraction

Produced by `backend/scripts/evaluate.py`, with the local rules adapter.

| Reference set | Extraction field accuracy | Hybrid 4-class accuracy | Gap precision / recall |
|---|---|---|---|
| Brake corner (AIAG-4 Excel + company PDF), rev A | 100 % | 88.9 % | 85.7 % / 100 % |
| Door handle (AIAG-VDA grouped Excel + AIAG grouped PDF), rev A | 100 % | 87.5 % | 100 % / 100 % |
| Coolant pump, **held-out** (FMEA as PDF, CP as Excel) | 100 % | 57.1 % | 85.7 % / 75.0 % |

The brake and door-handle sets were used during development. Only the coolant-pump set is held out. Gemini rows
are not reported: the GCP project has billing disabled, so no live Gemini metrics exist yet.

---

## Architecture

```
React + TypeScript (Vite, Tailwind, TanStack Query, React Flow, React Three Fiber, Recharts)
   │  /api
FastAPI (Cloud Run) ── background jobs (document processing, generation, training, evaluation, agent runs)
   ├─ Engine A  parsing → schema mapping (rules · template memory · ADK agent · engineer) → extraction
   │            → ADK Workflow: coverage relations + explanations → deterministic classification → findings
   │            → corrective actions → revalidation
   ├─ Engine B  images · approved regions · defect specs → generation (Imagen | procedural) → quality gate
   │            → dataset versions (leakage checks) → models (PatchCore / classifier / adapted)
   │            → real-defect evaluation → per-failure-mode feedback → corrective actions
   ├─ ADK layer google.adk.workflow.Workflow + LlmAgents with validated FunctionTools, persisted AgentRuns
   └─ Storage   SQLite JSON store (local) · local disk | private Cloud Storage bucket
```

* **Generic by design.**
  * Samples (`data/samples/<id>/`) and benchmarks (`data/benchmarks/<id>/`) are registry folders loaded
    through the public upload pipeline.
  * No product, template or dataset is referenced in platform code.
  * Verified on four document-schema families, including an unfamiliar German template that goes through
    engineer review and template memory.
* **ADK agents** (Workflow 1, implemented): schema_mapper, inspectability_assessor, relation_judge (bounded review
  loop), finding_explainer.
  * A human gate stops the workflow on unreviewed column mappings.
  * Live-model failures rerun deterministically, with the reason recorded.
  * Defect-spec, plausibility-review, performance-interpretation and corrective-action agents are next. See
    [docs/ADK_MIGRATION.md](docs/ADK_MIGRATION.md).
* **Traceability.** Every artefact carries the FMEA record id. The knowledge graph links:
  * failure mode → control → evidence → corrective action;
  * failure mode → defect spec → dataset → model → real-defect result.

## Status

| Capability | Status |
|---|---|
| Upload & extraction of user templates (PDF/Excel, grouped headers, engineer mapping review, template memory) | ✅ tested |
| Risk-to-control coverage audit, evidence links, corrective actions, revalidation | ✅ tested |
| Google ADK Workflow 1 (documents → findings) with tool validation, human gate, bounded loop, persisted runs, agent evaluation | ✅ tested with a scripted model; **live Gemini not measured** |
| Visual inspectability, approved regions, defect specs | ✅ tested |
| Synthetic generation: local procedural adapter | ✅ tested and measured |
| Synthetic generation: Imagen inpainting adapter | 🟡 implemented, tested with a fake client; **not run live** (billing) |
| Quality gate (structural, Gemini screening, engineer / documented policy) | ✅ (Gemini screening tested with a scripted client) |
| Dataset versions with leakage checks; training; real-defect evaluation; feedback → corrective action | ✅ tested and measured |
| Inspection workspace (real-time inference, heatmap, human decision, draft NCR) | ✅ tested |
| Knowledge graph, 3D viewer with approved mappings | ✅ |
| Cloud Run / GCS deployment | 🟡 configured (`Dockerfile`, `deploy/cloudrun.sh`), **not deployed** |
| Durable multi-instance persistence (Firestore) | ⬜ planned; SQLite with `--max-instances 1` |

## Quick start

```bash
cd backend && python -m venv .venv && .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/fetch_benchmark_data.py capsule                     # optional: real-defect benchmark data
python -m uvicorn app.main:app --port 8000
cd ../frontend && npm install && npm run dev                       # http://localhost:5173
```

Load a sample or the benchmark from the Projects page, or create a project and upload your own documents and
images. Gemini and Imagen are enabled with `FOUNDRY_GCP_PROJECT` (a project with billing),
`FOUNDRY_IMAGE_PROVIDER=imagen` and Application Default Credentials. See `.env.example`.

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
