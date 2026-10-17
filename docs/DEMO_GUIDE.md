# Demo guide (about 10 minutes)

Two registry projects are used, loaded through the same pipeline as user uploads:

| Project | Kind | Purpose |
|---|---|---|
| Exterior Door Handle DH-2210 | sample (synthetic documents) | Engine A on AIAG-VDA / AIAG templates, the 3D viewer, and the FMEA → defect-spec chain |
| Benchmark: Hard Capsule (MVTec AD) | benchmark (real photographs) | Engine B on real held-out defects: generation, training, real-defect evaluation, feedback |

A third sample (brake corner module, AIAG-4 templates) shows that a different template family needs no code changes.

Prerequisite for the benchmark: `python backend/scripts/fetch_benchmark_data.py capsule`. It downloads MVTec AD
capsule (CC BY-NC-SA 4.0, non-commercial) into the gitignored cache.

## Part 1: engineering knowledge (door handle)

1. **Projects → Samples & benchmarks → Exterior Door Handle → Load.** Two documents are processed as background
   jobs, and the audit runs automatically.
2. **Intake.** Open the PFMEA and show *Column interpretation*:
   * grouped AIAG-VDA headers ("Failure Analysis (Step 4) › Failure Mode (FM)") were mapped by rules;
   * "Process Work Element" and "AP" are deliberately not extracted;
   * the PDF control plan's grouped "Characteristics" / "Methods" headers were combined.
   Then show the **Visual inspectability** table. DH-01 *crack* is camera-inspectable, with the location quoted
   from the FMEA ("at the thin mounting joint near the handle base"). DH-06 *resin moisture* is not. Approve DH-01.
3. **(Optional) Generic templates.** Create a new project and upload a spreadsheet with unfamiliar, for example
   German, headers. The document stops at **mapping review** with sample values as evidence. Map the columns,
   confirm, and Foundry re-extracts. Upload the same template again and it is mapped from **template memory**.
4. **Risk audit.** DH-01 is *Requires review*. The only related control is C-04, a general visual inspection
   that does not target the high-risk crack location. DH-03 lacks a frequency; DH-08 has no matching control.
5. **3D.** The mounting joints (MJ-110) are highlighted. The return spring (RS-140) shows the **unmapped** state
   until an engineer approves a mapping.

## Part 2: from failure knowledge to measured inspection (capsule benchmark)

6. **Load the benchmark.** Its documents go through the same pipeline: CAP-01 crack, CAP-02 imprint, CAP-03
   poke, CAP-04 scratch, CAP-05 squeeze, and CAP-06 fill weight, which is not camera-inspectable. The 351 real
   images are imported as a background job.
   * 219 normal training images are split train/val with a fixed seed.
   * 23 normal and 109 defective test images are **held out** and read-only.
7. **Defect Studio.**
   * The approved regions (capsule shell, imprint zone) were drawn on normal training images only.
   * Draft a spec for each approved failure mode and approve it.
   * Generate an *FMEA-guided* batch and a *Random baseline* batch.
   * In the sample grid, toggle *source / generated / changed px*, show a failing structural check, and reject one
     sample with a reason.
   * Apply the documented *structural pass* policy to the rest.
8. **Model Lab.**
   * Create the three datasets. Leakage checks are shown as badges, with the manifest hash.
   * Train a model per dataset as background jobs, then **evaluate on held-out real defects**.
   * Read out recall with its 95 % interval, false-reject rate, image and pixel AUROC, and per-category recall.
9. **FMEA feedback.** Each failure mode with real test defects gets measured recall. For a below-target failure
   mode, click **Draft action**. The draft keeps three claims apart: documentation gap, measured model
   performance, and physical effectiveness (not established). It never changes the D rating.
10. **Inspect.** Upload a held-out image. Show the anomaly map, score against threshold, and triage outcome, then
    record a decision. A confirmed defect creates a **draft** NCR (not issued).
11. **Graph.** The failure mode now links to its defect spec → dataset → model → real-defect result.
12. **Evaluation page.** Show the controlled benchmark across seeds (A normal-only, B random synthetic,
    B2 FMEA types at random locations, C FMEA-guided), as measured by `scripts/run_vision_benchmark.py`. Report
    the result as it is, including if C does not win.

## Part 3: revalidation (door handle)

13. **Rework → Revalidation → Use the bundled revised control plan → Re-audit & compare.** Rev B adds C-08, a
    camera and magnifier crack check at the mounting joint, so DH-01 is **resolved in the documentation**. DH-07
    (control at a different step) remains open. Point out that documentation coverage is not inspection
    performance: that needs a new real-defect evaluation.

## Talking points

- The platform is generic: three template families, user-defined regions, any product images; samples and
  benchmarks are just registry folders.
- Gemini proposes (column mappings, inspectability, specs, sample screening, explanations); deterministic checks
  and engineers decide.
- Every result is measured and traceable to stored ids. Synthetic data and experimental models are labelled
  everywhere.
