# Foundry AI — Manufacturing Quality Intelligence

### From FMEA risk knowledge to evidence-backed controls, AI visual inspection, and continuous quality improvement.

**Google Cloud AI Builder Cup | Manufacturing: Intelligent Operations & Industrial Efficiency**

[**Live application**](https://foundry-ai-965593940167.us-central1.run.app) · [Architecture](#architecture) · [Evidence & benchmarks](#measured-results) · [Run locally](#quick-start) · [Limitations](#limitations-and-responsible-use)

> **The challenge:** Factories document possible failures in Process FMEAs (PFMEAs), manage safeguards in separate control plans, and often have too few real defective-product images to train a new visual inspector. Reviewing documentation and preparing inspection AI are disconnected tasks.
>
> **Foundry's approach:** Connect these tasks through the same failure-mode IDs, source evidence, inspection datasets, evaluation results, and engineer-reviewed corrective actions.

## What Foundry does

Foundry AI is a **multi-project manufacturing quality-assurance platform**, designed to process user-supplied PFMEAs and control plans across supported PDF/Excel layouts. It combines two connected engines:

| Engine | Purpose | Outputs |
|---|---|---|
| **A — Risk assurance** | Compare manufacturing failure modes with documented prevention and detection controls using Google ADK agents, Gemini on Vertex AI, and deterministic validation. | Evidence-linked potential coverage gaps; knowledge graph; corrective-action drafts; revised-document re-audits. |
| **B — Inspection intelligence** | Turn camera-inspectable FMEA risks into approved defect specifications, generate candidate synthetic defects, and train/evaluate visual inspection models. | Synthetic datasets; inspection predictions; held-out real-defect metrics; failure-mode-level feedback. |

**The closed loop:**

```text
User PFMEA + control plan
          |
          v
  Extract + map document columns (engineer review for uncertain mappings)
          |
          v
  Risk-to-control audit --------------> Evidence-linked findings
          |                                      |
          |                              Corrective-action draft
          v                                      |
  Camera-inspectable failures           Engineer approval
          |                                      |
          v                                      v
  Approved defect specifications        Revised control plan
          |                                      |
          v                                      v
  Targeted synthetic examples           Re-audit documented coverage
          |
          v
  Dataset quality gate + training
          |
          v
  Held-out real-defect evaluation
          |
          v
  Performance linked to original FMEA failure modes
          |
          +--------> Engineering review and improvement recommendations
```

**Human-in-the-loop throughout:** Engineers review uncertain document mappings, defect specifications, generated samples, and corrective actions. The platform does not automatically revise formal FMEA ratings or operate industrial machinery.

## See it in action

**Live prototype:** https://foundry-ai-965593940167.us-central1.run.app

The application has been demonstrated across distinct project examples:

- **Automotive door handle:** document-grounded risk-to-control audit and cited findings.
- **Brake corner module:** risk-to-component navigation using the knowledge graph and an engineer-approved 3D model mapping.
- **Capsule benchmark:** defect-generation example and measured inspection-performance feedback tied to FMEA failure modes.

These are examples within the same platform, **not a claim that all three projects have complete real-defect validation**. The door-handle sample lacks a held-out real-defect evaluation set.

> **Public-demo note:** AI and image-generation requests are rate-limited. If the service is temporarily unavailable, consult the repository's demo guide and evaluation artifacts. Add your public demo-video URL here before submission, if available.

## Key capabilities

| Capability | What it enables |
|---|---|
| **Flexible document intake** | PDF/Excel ingestion, grouped headers, schema mapping, engineer review, and template memory. |
| **Risk-to-control coverage audit** | Semantic matching of failure modes and controls, explicit checks for missing or ambiguous documented requirements, and source-linked findings. |
| **ADK-powered agent workflows** | Document mapping, inspectability assessment, control relationships, grounded explanations, defect specifications, plausibility review, feedback, and corrective-action drafting. |
| **Knowledge graph + 3D viewer** | Explore connections among failure modes, causes, controls, evidence, corrective actions, and explicitly mapped physical components. |
| **FMEA-guided defect generation** | Create candidate defects from approved failure types, regions, and normal images through a procedural or Gemini Image adapter. |
| **Quality and data gates** | Image screening, engineer sample review, versioned datasets, and leakage checks. |
| **Train + evaluate inspection models** | Compare normal-only, random-synthetic, and FMEA-guided approaches on held-out real defects. |
| **Inspection + feedback** | Produce anomaly heatmaps and reviewable decisions; relate measured detection performance to documented manufacturing risks. |
| **Corrective-action revalidation** | Draft actions for approval, ingest revised control plans, and recheck previously identified documentation gaps. |

**Important engineering distinction:** A risk having a documented control does not establish that control's physical effectiveness. Similarly, a visually compelling generated image does not prove improved detection of real defects.

## Architecture

```text
Quality engineers  ->  React + TypeScript frontend
                             |
                             v
                  FastAPI on Google Cloud Run
                  (projects, APIs, background jobs, live progress)
                             |
                 +-----------+------------+
                 |                        |
                 v                        v
       Google ADK workflows       Deterministic Python services
       Gemini on Vertex AI       PDF / Excel parsing, risk rules,
       validated FunctionTools   graph construction, image checks,
       persisted agent runs      PyTorch models, evaluation metrics
                 |                        |
                 +-----------+------------+
                             |
              +--------------+--------------+
              |              |              |
          Firestore     Cloud Storage   Vertex AI / Gemini
          project data  private assets  language + image
          audit history datasets/models generation
```

### Google Cloud and application stack

- **AI:** Gemini 2.5 Flash on Vertex AI; Gemini 3.1 Flash Image for tested image edits; **Google ADK 2.12** for coordinated, tool-validated agent workflows.
- **Application:** React, TypeScript, Vite, TanStack Query, FastAPI, Pydantic.
- **Engineering documents:** PyMuPDF, openpyxl, schema mapping, deterministic checks.
- **Computer vision:** PyTorch, ResNet-18 features, PatchCore, synthetic-defect classifier, image/pixel-level evaluation.
- **Visualization:** React Flow knowledge graph; Three.js/React Three Fiber 3D component viewer; Recharts.
- **Infrastructure:** Cloud Run, private Cloud Storage, Firestore, Cloud Build, Artifact Registry, Secret Manager.
- **Local development:** SQLite and local files are supported alternatives to cloud persistence and storage.

### ADK workflows

| Workflow | Main agent responsibilities | Human oversight |
|---|---|---|
| **W1 — Documents to findings** | Schema mapper, inspectability assessor, relation judge with bounded review, finding explainer. | Engineer review of uncertain mappings and findings. |
| **W3 — Defect specification** | Propose camera-visible defect specifications grounded in FMEA records. | Specifications remain drafts until approved. |
| **W4 — Plausibility review** | Examine source, generated, and region images. | Sample approval or documented review policy. |
| **W5 — Performance feedback** | Interpret measured inspection metrics against linked failure modes. | Engineer reviews conclusions. |
| **W6 — Corrective action** | Draft evidence-backed actions with validation and bounded retries. | Engineer edits and approves changes. |

Risk scores, extraction checks, numerical metrics, and dataset leakage checks are handled by deterministic code rather than delegated solely to an LLM. Revalidation runs the document-to-findings workflow against revised control-plan records.

## Measured results

The following measurements are **reported by the project evaluation artifacts** referenced below. They describe particular test sets and runs; they are **not guarantees for arbitrary factory documents or production lines**.

### 1. Visual inspection: held-out real defects

**Dataset:** MVTec AD **capsule** (benchmark data downloaded separately; not redistributed). This experiment used **175 normal training/source images**, **44 validation normals** for threshold selection, and **109 held-out real defect images plus 23 held-out normal images**. The source's protocol reports three seeds, 25 epochs, one synthetic sample per training image, and a consistent 95th-percentile validation-normal threshold rule.

**Crucial methodology note:** These published benchmark runs used the **local procedural synthetic-defect generator**. A separate live Gemini Image edit was demonstrated, but the benchmark figures below **must not be represented as results from Gemini-generated training images**.

| Compared approach | Image AUROC (%) | Pixel AUROC (%) | Real-defect recall (%) | False-reject rate (%) |
|---|---:|---:|---:|---:|
| **A — Normal-only PatchCore** | **98.1 ± 0.2** | **98.8 ± 0.0** | 81.3 ± 0.5 | **1.5 ± 2.5** |
| **B — Random synthetic + adapted PatchCore** | 96.7 ± 1.2 | 98.5 ± 0.2 | 71.6 ± 4.9 | 0.0 |
| **B2 — FMEA defect types at random locations + adapted PatchCore** | 96.4 ± 1.6 | 98.3 ± 0.3 | 63.0 ± 8.3 | 0.0 |
| **C — FMEA-guided + adapted PatchCore** | 97.6 ± 1.2 | **98.8 ± 0.1** | **82.3 ± 3.2** | 4.3 ± 4.3 |

*Mean ± standard deviation over three seeds.*

**Interpretation:**

- **FMEA-guided training outperformed random synthetic training in all reported seeds** in the adapted-PatchCore comparison. Mean real-defect recall was **82.3% versus 71.6%**.
- Keeping defect types but randomizing their locations reduced recall, supporting the value of **failure-location guidance** in this experiment.
- **FMEA-guided did not demonstrate an overall advantage over normal-only PatchCore**: image AUROC was slightly lower and the false-reject rate higher. Gains differed by defect category.
- Standalone classifiers trained on these synthetic defects generalized poorly; the benchmark also reports that result rather than concealing it.

**Read the methodology before drawing production conclusions:** `docs/VISION_METHOD.md` documents that the adapted-PatchCore fusion approach was introduced after an initial smoke run on the same test set. This makes the overall comparison exploratory, rather than a fully pre-registered independent validation. Category test sizes are also small.

**Reproducibility:** `data/evaluation/vision_results/mvtec_capsule_20261017T120322Z.md` · `backend/scripts/run_vision_benchmark.py`

### 2. Risk-to-control audit: live Google ADK + Gemini

Reported four-class classification results for live **Gemini 2.5 Flash on Vertex AI**, compared against deterministic rules-only auditing:

| Reference set | ADK + Gemini accuracy | Rules-only accuracy | Gap precision / recall (agents) |
|---|---:|---:|---:|
| Brake corner, rev A | **100%** | 88.9% | 100% / 100% |
| Brake corner, rev B | **100%** | 88.9% | 100% / 100% |
| **Coolant pump — held out** (PDF FMEA, Excel control plan) | **85.7%** | 57.1% | 100% / 87.5% |
| Door handle, rev A | 87.5% | 87.5% | 100% / 100% |
| Door handle, rev B | 100% | 100% | 100% / 100% |

**Extraction field accuracy was reported as 100% on these reference sets**, not across every possible document template.

Additional reported checks: no tool-order violations; 97–100% of agent quotes matched source evidence; validation rejected and logged some tool calls. **Known weaknesses:** only the coolant-pump set was fully held out; results varied across earlier live runs; and control-link precision on door-handle sets was approximately 47%, despite stronger final classifications.

**Evidence:** `data/evaluation/agent_results/latest.json` · `backend/scripts/evaluate.py` · `POST /api/agents/evaluate`

### 3. Large-document Cloud Run test

A **synthetically generated** 58-page PFMEA with **1,000 failure modes** and 42-page control plan with **867 records** was processed through the deployed document and Gemini audit pipeline.

| Step / measure | Reported result |
|---|---:|
| Extracted records | 1,000 failure modes + 867 controls |
| PDF extraction | **42 seconds** |
| ADK/Gemini analysis | **27 minutes** |
| Failure modes judged by Gemini | 1,000 / 1,000 |
| Binary documented-vs-gap agreement with constructed labels | **96.8%** (968 / 1,000) |
| Model calls / tool calls / rejected tool calls | 6,294 / 14,163 / 151 |

This demonstrates large-batch processing with progress updates, **not instant analysis**. The test documents have regular generated language, and Gemini quota influenced runtime.

**Evidence:** `data/evaluation/scale_cloud_report.json` · `backend/scripts/generate_large_docs.py`

## Why the approach is different

Conventional quality-management and machine-vision workflows may treat engineering risk documents, inspection datasets, and detection performance as separate artifacts. Foundry creates a **traceable chain**:

**FMEA failure mode → documented control → evidence → approved visual defect specification → dataset and inspection model → measured detection → engineering feedback → reviewed control-plan revision.**

The main research question is not whether a model can generate convincing defect images. It is **whether engineering-guided synthetic defects improve detection of real, unseen defects over appropriate baselines**, while preserving auditability of the manufacturing decision process.

## Quick start

> The instructions below follow the source repository's documented scripts. Run them **from the repository root** and configure required credentials/services before enabling live Vertex AI features.

### Backend

**macOS / Linux**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m uvicorn app.main:app --port 8000
```

**Windows PowerShell**

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m uvicorn app.main:app --port 8000
```

### Frontend

Open another terminal from the repository root:

```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:5173**. Use the Projects page to load an available sample/benchmark project or create a project and upload supported documents and images.

### Optional benchmark dataset

```bash
cd backend
python scripts/fetch_benchmark_data.py capsule
```

Respect the MVTec AD dataset license and attribution conditions; the dataset is **not included** in this repository.

### Google Cloud configuration

Use **Application Default Credentials** and the variables documented in `.env.example`:

```dotenv
FOUNDRY_GCP_PROJECT=your-google-cloud-project-id
FOUNDRY_IMAGE_PROVIDER=gemini_image
FOUNDRY_DATABASE_BACKEND=firestore
FOUNDRY_STORAGE_BACKEND=gcs
FOUNDRY_GCS_BUCKET=your-private-bucket-name
```

Firestore/GCS options are optional for local development; use local database/storage adapters as appropriate. Vertex AI access requires a configured, billed project and suitable permissions. Never commit keys or `.env` secrets.

For the documented cloud deployment path, see `deploy/cloudrun.sh`. Review resources and spend before deployment.

### Reproduce evaluations

```bash
cd backend
python -m pytest -q
python scripts/evaluate.py
python scripts/run_vision_benchmark.py --seeds 0 1 2
```

The source README documented **104 tests** at the time it was provided; verify the latest count in your own repository before publishing a number. The visual benchmark was estimated to take about **55 minutes on CPU** in that environment.

## Implementation status

The original project README reports the following—not independently verified here against source code or cloud resources:

| Area | Reported status |
|---|---|
| User document ingestion, schema mapping, human review | Tested |
| Risk coverage auditing, evidence, corrective actions, revalidation | Tested |
| ADK W1, W3, W4, W5, W6 | Tested using a scripted model; **W1 evaluated live on Gemini** |
| Gemini Image editing adapter | Live edit verified; distinct from the reported procedural benchmark |
| Procedural synthesis, training, held-out evaluation, feedback | Tested and measured |
| Knowledge graph and engineer-approved 3D component mapping | Implemented |
| Live inspection workspace, anomaly heatmap, draft non-conformance report | Tested |
| Cloud Run, private Cloud Storage, Firestore | Reported deployed / live |

For engineering decisions, inspect the actual code, logs, evaluation artifacts, and current deployment—not just this summary.

## Limitations and responsible use

- **Not a safety certification.** Foundry assesses *documented* risk coverage and inspection performance; it does not certify machinery, process capability, or real-world control effectiveness.
- **Human review is mandatory** for defect specifications, synthetic training sample acceptance, corrective actions, and formal FMEA/control-plan changes.
- **Template support is broad but bounded.** The source reports multiple validated schema families; unfamiliar layouts may require engineer mapping review. Scanned-document OCR is identified as future work.
- **Model effectiveness is product-specific.** Synthetic examples do not guarantee reliable real-defect detection. A new product needs its own validation data and acceptance criteria.
- **Visual defects are only a subset of FMEA risks.** Nonvisual failure modes remain in the risk-assurance path rather than being forced into camera inspection.
- **The research benchmark uses procedural synthetic defects.** The separate Gemini Image edit establishes that the image adapter works, not that it produced the benchmark gains.
- **Observed limitations remain visible:** small per-defect test sets, one held-out risk-audit reference set, imperfect control-link precision, and quota-dependent latency.
- **Prototype access controls:** The source reports a public rate-limited demo and no in-app sign-in. Production multi-tenant identity and authorization require further work.
- **Licensing:** MVTec AD carries noncommercial/share-alike conditions; check permitted hackathon and downstream use before redistribution or commercialization.

## Roadmap

1. Expand expert-reviewed, genuinely held-out PFMEA/control-plan test sets and improve control-link precision.
2. Repeat the controlled visual benchmark with validated Gemini Image-generated defects, keeping independent held-out real-defect evaluation.
3. Add scanned-document OCR for additional real-world PFMEA templates.
4. Improve long-running-job resilience, quotas, and scalable training execution.
5. Add production-grade authentication, authorization, project isolation, and signed approvals.
6. Conduct factory pilots using permitted real engineering documents and line imagery, with validated operational acceptance criteria.

## Repository documentation

- [`docs/FOUNDRY_3_PLAN.md`](docs/FOUNDRY_3_PLAN.md) — project plan and audit
- [`docs/VISION_METHOD.md`](docs/VISION_METHOD.md) — training and evaluation methodology
- [`docs/ADK_MIGRATION.md`](docs/ADK_MIGRATION.md) — ADK implementation details
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — underlying risk-assurance architecture
- [`docs/DEMO_GUIDE.md`](docs/DEMO_GUIDE.md) — walkthrough and demonstration guidance
- [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) — known limitations and public-demo guardrails

---

**Foundry AI connects what could go wrong, which controls address it, how visual inspection performs on real defects, and what engineers should review next.**
