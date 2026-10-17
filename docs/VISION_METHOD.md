# Engine B: FMEA-guided visual inspection, method

This document describes how Foundry turns FMEA failure knowledge into synthetic defect data, trains inspection
models, and measures them on real, held-out defects. Measured results are in `data/evaluation/vision_results/`
and in the README. They are produced only by `backend/scripts/run_vision_benchmark.py` and never typed by hand.

## 1. Chain of evidence

```
FMEARecord (source row) ─▶ VisualAssessment (camera-inspectable?, category, quoted location)  ── engineer approval
          │                              │
          │                        ImageRegion (2-D polygon on normal training images)          ── engineer approval
          ▼                              ▼
     DefectSpec (category, appearance, size bounds, region, FMEA quote)                         ── engineer approval
          ▼
     GenerationBatch ─▶ SyntheticImage (source image, intended mask, measured changed pixels,
                                        generator provenance, seed, quality checks)             ── review / policy
          ▼
     DatasetVersion (immutable hashed manifest + leakage checks)
          ▼
     InspectionModel (method, config hash, seed, threshold rule, artifact)
          ▼
     EvaluationRun on the held-out REAL test set ─▶ InspectionFeedback per failure mode ─▶ CorrectiveAction (draft)
```

Each arrow is a stored identifier. The knowledge graph draws only these edges.

## 2. Synthetic defects

* **Adapters.** `ImagenInpaintGenerator` (Imagen editing on Vertex AI, `EDIT_MODE_INPAINT_INSERTION` with a
  user-provided mask) and `ProceduralDefectGenerator` (local, classical synthesis of the generic taxonomy: crack,
  scratch, discoloration, deformation/dent, contamination, missing/excess material, marking). Every sample records
  which one produced it. A procedural sample is never presented as Google output.
* **Strategies.**
  * `fmea_guided`: categories, appearance and size from approved specs, placed inside the approved region,
    intersected with the part foreground.
  * `random`: uniformly random generic category, uniformly random location anywhere in the image, generic size
    bounds. It uses no FMEA knowledge.
  * `fmea_types_random_location` (ablation): FMEA categories and sizes, but random location. It isolates the
    contribution of location knowledge.
* **Masks.** Each sample keeps three masks:
  * *intended*: the requested edit region;
  * *actual*: pixels that really changed, measured by differencing against the source;
  * *reviewed*: the engineer's annotation, if any.
  Training uses the reviewed mask when one exists, otherwise the actual mask. The intended mask is never used as
  ground truth.

## 3. Quality gate

| Stage | What | Decides |
|---|---|---|
| A, deterministic | decode, dimensions, visible change (≥ 20 px), share of changed pixels outside the dilated region (≤ 5 %), background SSIM (≥ 0.97), duplicate of another sample from the same source (mask IoU ≤ 0.8), metadata linkage | `structural_passed` |
| B, Gemini multimodal | matches category, in region, plausible for material, unintended changes | screening signal only |
| C, engineer | approve / reject with reason | dataset admission |

Benchmarks with hundreds of samples may use a documented **policy** (`structural_pass`) instead of individual
review. The policy name and the person who applied it are recorded on every sample, in the dataset manifest and
in the benchmark report.

## 4. Leakage control

* Real defect images are always in the `test` split. Normal images are split train/val once, with a fixed seed,
  and acquisition groups are never split.
* Generation sources must be normal training images. The API rejects validation and test images.
* Before a dataset version is created, these checks run:
  * no test image ids;
  * no file shared with the test set (SHA-256);
  * no shared acquisition group;
  * synthetic sources come from the training split;
  * no near-duplicates of test images.
* The near-duplicate check uses 64×64 greyscale mean absolute difference below 0.5 grey levels. Perceptual
  hashes were tried first and rejected, because measurement showed that every image of a fixtured part has the
  same hash (median Hamming distance 0). On MVTec capsule, the nearest train→test difference (median 1.78) is
  no smaller than the nearest train→train difference (median 1.57), so no duplicates were found.
* The held-out real test set (`purpose = real_test`) cannot be used to create a model.

## 5. Models

All approaches share the same frozen ImageNet ResNet-18. Patch features come from layer2 and layer3, with 3×3
average aggregation, on a 32×32 grid at 256 px input. The approaches therefore differ only in their training data.

* **A, normal-only.** PatchCore memory bank of normal-patch features (greedy k-center coreset of 1 %, at least 1,000 patches). The patch
  score is the distance to the nearest normal patch.
* **B / B2 / C, synthetic.** An identical 1×1-conv head (384 → 128 → 1), trained with BCE:
  * normal patches are labelled 0;
  * patches with at least 15 % changed pixels are labelled 1;
  * ambiguous border patches are ignored;
  * positives get a class-balance weight.
  The same epochs, learning rate and seed set are used for every synthetic arm, and the number of synthetic
  samples is the same (one per training image per seed).
* **B / B2 / C, adapted (fused).** The normal-only PatchCore model adapted with that arm's classifier. The patch
  score is `z(PatchCore distance) + z(classifier logit)`, where each term is standardised with the mean and SD of
  its patch scores on validation normals. Weights are fixed and equal, and were never tuned on defect data.
* **Threshold.** For every model, the 0.95 quantile of image scores on validation normals (a target false-reject
  rate of about 5 %). No defect image is used to set it.

**Design history, disclosed.** The first smoke run (1 seed, 3 epochs) evaluated only the head-only variants. All
three synthetic arms were close to chance at image level (image AUROC 57–60 %, against 97.9 % for normal-only
PatchCore): a classifier trained only on procedural defects learns the artefacts, not anomalies. The fused
variant was added after that observation, which was made on the real test set. Both variants are therefore
reported in every run, and the fused results must be read as one revised design, not as a pre-registered
hypothesis.

## 6. Metrics

On the held-out real test set the evaluation reports:
* image-level recall, precision, false-reject rate and false negatives at the threshold, with 95 % Wilson intervals;
* image AUROC with a bootstrap 95 % interval;
* pixel AUROC against the dataset's ground-truth masks;
* per-category and per-failure-mode recall, through an explicit label → failure-mode mapping;
* latency.

Results are reported per seed and aggregated as mean ± SD.

## 7. Feedback

For every failure mode with mapped real defects, an `InspectionFeedback` stores n, detected, recall with its CI and
false negatives. `adequate` is set only when there are at least 10 examples (target recall configurable, default
0.9). Below-target feedback can be turned into a draft corrective action attached to the latest audit finding of
that failure mode. Foundry never changes FMEA detection ratings. It keeps three claims apart:
* documentation gap addressed;
* inspection-model performance measured;
* physical control effectiveness (not established).

## 8. Limitations

* The benchmark product (a capsule) is not the door-handle sample. The door-handle sample has no real defect images,
  so its real-defect validation is reported as incomplete.
* Procedural defects are a simplified model of real defects. Whether FMEA guidance helps can differ for
  photorealistic generators (Imagen), which could not be run without billing on the GCP project.
* The benchmark regions and the label → failure-mode mapping were configured by the developers, not by a qualified
  quality engineer.
* Small test sets (about 20 images per category) give wide confidence intervals. Differences inside overlapping
  intervals are not claimed as improvements.
