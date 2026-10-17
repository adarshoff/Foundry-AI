# Foundry AI 3.0 — Codebase audit, gap analysis and refactoring plan

> This is the original plan. For what is built and measured now, see the README (Status, Measured results)
> and docs/LIMITATIONS.md.

Status: living document. Sections marked **[measured]** contain results from executed code; everything else is
design intent.

## 1. Audit of the 2.0 codebase (2026-10-17)

Baseline: 62 backend tests pass (`pytest -q`, 36 s). Engine A (document → audit → action → revalidation) is real
and evidence-linked. Findings of the audit:

| # | Area | Finding | Severity |
|---|---|---|---|
| A1 | Demo coupling | `POST /demo/load` and `/demo/revised-control-plan` read one hardcoded `data/demo/manifest.json`. Only one sample can exist; samples, benchmarks and user projects are not distinguished (`Project.is_demo` only). | High |
| A2 | Domain coupling | `services/text.py` `CONCEPT_GROUPS` contains product-specific groups (`brake_disc`, `bearing`) from the old demo. No plastics / moulding / surface-defect vocabulary. | Medium |
| A3 | Schema mapping | Header → field mapping is regex-only for AIAG-4 English vocabulary; Gemini is asked only for leftovers. The mapping is not persisted, has no confidence, cannot be reviewed or corrected, and cannot be re-applied without re-upload. Unknown columns are silently dropped when Gemini is unavailable. | High |
| A4 | Header layouts | Single header row only. AIAG-VDA 2019 sheets use grouped two-row headers ("Current Controls" › "Prevention (PC)") — not detected. | High |
| A5 | Data model | FMEA lacks product id, defect type, defect location and camera-inspectability; control plan lacks inspection type. | High |
| A6 | Processing | Uploads are extracted synchronously inside the request; no job entity, no progress, no status endpoint. | Medium |
| A7 | Engine B | Not present: no images, regions, defect specs, generation, sample QA, datasets, training, inference, evaluation or feedback. | Critical |
| A8 | Graph | Graph stops at corrective actions; no dataset / model / evaluation nodes. | Medium |
| A9 | Google Cloud | Gemini code paths exist but are only exercised with a scripted client. Live calls fail: project `gemini-integration-452515` has `billingEnabled: false` (403, re-verified 2026-10-17). No image-generation integration. | Blocking (external) |
| A10 | Persistence | SQLite on local disk; on Cloud Run this is ephemeral (`--max-instances 1` workaround). | Medium |
| A11 | Frontend | "Launch demo line", "Use sample revision B (demo)" and a "procedurally generated" disclaimer are bound to the single demo. | Low |
| A12 | Mocks | No mocked AI results found in the product code paths. Local adapters are labelled with `Provenance.provider="local_rules"` and visible fallback reasons. | OK |

## 2. Separation of concerns (target)

```
backend/app/                  GENERIC PLATFORM — no product, dataset or template names
  services/ (documents)       parsing, schema mapping, extraction, audit, actions, revalidation, graph
  services/vision/            images, regions, defect specs, generation adapters, sample QA, datasets,
                              training, inference, evaluation, FMEA feedback
  jobs.py                     asynchronous job runner (document processing, generation, training, evaluation)
data/samples/<id>/            SAMPLE PROJECTS — manifest.json + files, loaded through the public upload pipeline
data/benchmarks/<id>/         BENCHMARK PROJECTS — manifest.json + benchmark FMEA/CP written for the public
                              product + fetch script; dataset files land in data/benchmarks/_cache (gitignored)
data/runtime/                 USER PROJECTS — database + object storage (local) / Firestore + GCS (cloud)
```

Rules enforced by tests:
* Generic code never branches on project kind except to label output (`Project.kind ∈ {user, sample, benchmark}`).
* Sample and benchmark loaders call the same service functions as the upload endpoints.
* Benchmark real-defect images are stored as a read-only `real_test` dataset; they can never be selected as
  generation sources or training data (enforced in dataset construction, tested).

## 3. Shared identifiers and traceability

Every artefact in both engines points at the same **`FMEARecord.id`** (internal, stable) and carries
`fmea_key` (the identifier written in the document, stable across revisions):

```
Document ─▶ FMEARecord ─▶ Finding (audit) ─▶ CorrectiveAction ─▶ Document revision ─▶ Finding (revalidation)
                │
                ├─▶ VisualAssessment (camera-inspectable?)      provenance + engineer status
                ├─▶ ImageRegion (approved 2-D region, per view)  engineer-approved only
                ├─▶ DefectSpec ─▶ SyntheticImage ─▶ SampleReview ─▶ DatasetVersion
                │                                                      │
                └─────────────────────────────── InspectionModel ◀─ TrainingRun
                                                       │
                                     EvaluationRun (per failure mode metrics) ─▶ InspectionFeedback ─▶ CorrectiveAction
```

`SourceRef` (document, page/sheet, row, verbatim text) is attached to every extracted record and copied by
reference (record id), never paraphrased, into specs, feedback and actions.

## 4. Dynamic document processing (first implementation milestone)

1. **Parse** (deterministic): PDF tables (PyMuPDF), Excel sheets (openpyxl, merged cells), now with
   **multi-row header synthesis**: when a group row sits above a sub-header row the two are combined
   ("Current Controls › Prevention").
2. **Propose schema mapping** per table column with a confidence and method:
   * `rules` — vocabulary covering AIAG-4 and AIAG-VDA 2019 terminology (FM/FC/FE/PC/DC, AP, …).
   * `template_memory` — header→field mappings an engineer confirmed earlier in the same project
     (revisions of the same template map automatically).
   * `gemini` — Gemini proposes a field + confidence for remaining headers, given headers and sample rows
     wrapped as untrusted data; output restricted to real headers and schema fields.
   * `engineer` — manual mapping.
3. **Review gate**: a column is `needs_review` when unmapped with sample content, mapped by Gemini with
   confidence < 0.8, or in conflict (two columns → one field). If any core field is missing or a column needs
   review, the document stops at status `mapping_review` and shows the proposal; records are still extracted
   from the confident columns so nothing is hidden. The engineer confirms or edits the mapping and Foundry
   **re-extracts from the stored original file**.
4. **Extract** records with source references. Missing values stay `None`.
5. **Visual inspectability assessment** per failure mode (`camera_inspectable`: yes / no / uncertain,
   defect category from a generic taxonomy, location text quoted from the FMEA, basis, provenance). Gemini
   when available; deterministic keyword adapter otherwise. Always `proposed` until an engineer approves.
6. All of this runs as a **job** with stages and progress; the API returns immediately with the job id and the
   UI polls job status.

Verification: at least three document schemas with different vocabulary and layout (AIAG-4 single-row Excel,
AIAG-VDA grouped-header Excel, PDF tables with different column order, and a non-standard header set that must
go through engineer review), with automated tests asserting field-level extraction.

## 5. Gemini / Google Cloud integration strategy

| Use | Service | Status |
|---|---|---|
| Schema mapping proposals, free-text extraction, semantic control matching, explanations, corrective drafts, visual-inspectability assessment, defect-spec drafting | Gemini on Vertex AI (`google-genai`, schema-constrained JSON) | Implemented with scripted-client tests; live blocked by billing |
| Multimodal synthetic-sample review | Gemini (image + text input) | Planned, same client |
| Targeted defect generation | Imagen editing on Vertex (`imagen-3.0-capability-001`, `edit_image`, `EDIT_MODE_INPAINT_INSERTION`, `MaskReferenceImage(MASK_MODE_USER_PROVIDED)`) — SDK surface verified in `google-genai` 2.31.0; model availability/quota **not verifiable until billing is enabled** | Adapter + local procedural adapter |
| Object storage | Cloud Storage (private bucket) | Implemented adapter |
| Durable state | Firestore (Native) behind the existing `Database` interface | Planned; SQLite locally |
| API + orchestration | Cloud Run | Configured, not deployed (needs approval) |
| Training | Local background job; same entrypoint packaged for Vertex AI custom training | Local implemented first; managed run needs approval |

Every Google call: timeout, bounded retries, permanent-error fast-fail, concurrency limit, visible fallback with
reason, no prompt/response logging.

## 6. Synthetic data and annotation strategy

* Generation adapters behind one interface: `ImagenInpaintGenerator` (Google) and `ProceduralDefectGenerator`
  (local, classical CV: crack, scratch, burn/discoloration, deformation/dent, contamination, missing material).
  The provider is recorded on every image; procedural images are never labelled as Google output.
* Three masks are stored separately: **intended** (the approved region / edit mask), **actual** (pixel
  difference vs. the source, thresholded and cleaned), **reviewed** (engineer-accepted annotation; empty until
  review). Training uses `actual` only after Stage-A checks; `reviewed` when present.
* Quality gate: Stage A deterministic (decode, dimensions, change outside the dilated intended region,
  background SSIM, near-duplicate perceptual hash, metadata consistency) → Stage B Gemini multimodal screen
  (signal, not proof) → Stage C engineer approve/reject with reason. Only approved samples enter a
  `DatasetVersion`. Benchmark experiments may use an *auto-approval policy* (Stage A pass) which is recorded in
  the dataset manifest, because hundreds of samples cannot be hand-reviewed; this is disclosed in results.

## 7. Visual inspection model strategy

Shared frozen backbone (ImageNet ResNet-18, layers 2+3 patch features) so that all three approaches differ only
in training data:

* **A — normal-only:** PatchCore-style memory bank of normal patch features (coreset-subsampled); anomaly score =
  nearest-neighbour distance; image score = max patch score.
* **B — random synthetic:** lightweight patch classifier head trained on normal + synthetic defects placed at
  uniformly random locations with generic defect types (no FMEA knowledge).
* **C — FMEA-guided synthetic:** same head, same budget and sample count, defects generated from approved
  defect specs (category, appearance, location region).

Selected for CPU feasibility (C: drive has 4 GB free; CUDA wheels not installed) and because frozen features
make the comparison controlled. Models are versioned with config hash, dataset version and seed.

## 8. Controlled evaluation methodology

* Benchmark: a public real-defect dataset (MVTec AD category, CC BY-NC-SA 4.0, downloaded by script, not
  redistributed). A benchmark FMEA + control plan for that product is written as ordinary documents and goes
  through the normal pipeline, so failure-mode ids link to evaluation results exactly as for user projects.
* Splits: `train/good` → 80 % training normals (also generation sources) / 20 % validation normals (threshold
  selection). `test/*` → held-out real test set, never used for training, generation or thresholding (tested).
* Threshold: per model, at a fixed false-reject target on validation normals (e.g. 5 %), identical rule for
  A/B/C. Threshold-free image AUROC and pixel AUROC also reported.
* Metrics: recall, precision, false-reject rate on real test normals, FN count, per-defect-category recall,
  pixel-level AUROC where masks exist, latency; 95 % Wilson intervals for rates and bootstrap intervals for AUROC;
  several generation/training seeds.
* Real defect categories are mapped to benchmark failure-mode ids by an explicit, versioned mapping file.
* Results are written exactly as measured — including if C does not beat A or B.

## 9. Implementation sequence

1. Project kinds, sample/benchmark registries, generic concept vocabulary (A1, A2, A11).
2. Schema mapping with review + template memory, multi-row headers, extended fields, re-extraction (A3–A5).
3. Job runner + document processing status (A6).
4. Visual inspectability assessment + defect taxonomy.
5. Multi-schema test corpus (door-handle AIAG-VDA sample, existing AIAG-4 sample, PDF held-out, non-standard).
6. Engine B: images, views, regions, defect specs, generators, sample QA, dataset versions.
7. Training, inference, evaluation (A/B/C) on the benchmark; FMEA feedback → corrective actions.
8. Graph extension, 3D for uploaded assets, frontend screens.
9. Firestore adapter, Cloud Run deployment (with approval), documentation of measured results.
