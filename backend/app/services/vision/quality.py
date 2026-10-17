"""Synthetic-sample quality gate.

Stage A (deterministic, always): decode / dimensions, change measured by differencing, change outside the
dilated intended region, background SSIM, near-duplicates (perceptual hash), metadata consistency.
Stage B (Gemini multimodal, when available): does the visible defect match the requested category / region /
material, and are there unintended modifications? A screening signal, never proof of physical realism.
Stage C (engineer): approve / reject with a reason — the only route into an engineer-approved dataset.
"""

from __future__ import annotations

import numpy as np
from pydantic import BaseModel

from ...llm import GeminiClient, LLMError
from ...schemas import GeminiSampleReview, QualityCheck
from .imaging import diff_mask, mask_iou, ssim_gray

MAX_OUTSIDE_FRACTION = 0.05  # changed pixels outside the dilated intended region / all changed pixels
MIN_CHANGED_PIXELS = 20
MIN_BACKGROUND_SSIM = 0.97
DUPLICATE_IOU = 0.8  # same base image and (almost) the same changed pixels


def structural_checks(source: np.ndarray, generated: np.ndarray, intended: np.ndarray,
                      same_base_masks: list[np.ndarray], metadata_ok: bool = True) -> tuple[list[QualityCheck], np.ndarray]:
    """Returns (checks, actual changed-pixel mask). ``same_base_masks``: actual masks of earlier samples generated
    from the same source image (a duplicate is the same source with nearly the same change)."""
    import cv2

    checks: list[QualityCheck] = []
    same_shape = source.shape == generated.shape
    checks.append(QualityCheck(name="dimensions", passed=same_shape,
                               detail=f"{generated.shape[1]}x{generated.shape[0]} vs source "
                                      f"{source.shape[1]}x{source.shape[0]}"))
    if not same_shape:
        return checks, np.zeros(source.shape[:2], np.uint8)
    actual = diff_mask(source, generated)
    changed = int(actual.sum())
    checks.append(QualityCheck(name="visible_change", passed=changed >= MIN_CHANGED_PIXELS, value=changed,
                               threshold=MIN_CHANGED_PIXELS, detail="pixels changed by the generator"))
    allowed = cv2.dilate(intended, np.ones((15, 15), np.uint8))
    outside = int((actual & (1 - allowed)).sum())
    frac = outside / changed if changed else 0.0
    checks.append(QualityCheck(name="change_outside_region", passed=frac <= MAX_OUTSIDE_FRACTION, value=round(frac, 4),
                               threshold=MAX_OUTSIDE_FRACTION, detail=f"{outside} changed pixels outside the region"))
    background = (1 - allowed).astype(np.uint8)
    ssim = ssim_gray(source, generated, background)
    checks.append(QualityCheck(name="background_ssim", passed=ssim >= MIN_BACKGROUND_SSIM, value=round(ssim, 4),
                               threshold=MIN_BACKGROUND_SSIM, detail="similarity outside the edit region"))
    overlap = max((mask_iou(actual, m) for m in same_base_masks), default=0.0)
    checks.append(QualityCheck(name="near_duplicate", passed=overlap <= DUPLICATE_IOU, value=round(overlap, 3),
                               threshold=DUPLICATE_IOU,
                               detail="overlap with earlier samples generated from the same source image"))
    checks.append(QualityCheck(name="metadata", passed=metadata_ok, detail="spec / failure-mode / source linkage"))
    return checks, actual


class _Review(BaseModel):
    matches_category: bool
    in_intended_region: bool
    plausible_for_material: bool
    unintended_changes: bool
    rationale: str


REVIEW_SYSTEM = """You screen synthetic defect images for a manufacturing inspection dataset. You receive the
original image, the generated image and the intended edit region (white = region). Judge only what is visible.
Be strict: if the defect is not clearly visible, matches_category is false. This is a screening step; an engineer
makes the final decision."""


def gemini_review(llm: GeminiClient, source_png: bytes, generated_png: bytes, mask_png: bytes, category: str,
                  description: str, material: str | None) -> GeminiSampleReview:
    from google.genai import types

    parts = [
        types.Part.from_text(text=f"Requested defect category: {category}\nDescription: {description}\n"
                                  f"Material: {material or 'not stated'}\nImage 1 = original, image 2 = generated, "
                                  "image 3 = intended region mask."),
        types.Part.from_bytes(data=source_png, mime_type="image/png"),
        types.Part.from_bytes(data=generated_png, mime_type="image/png"),
        types.Part.from_bytes(data=mask_png, mime_type="image/png"),
    ]
    result = llm.generate(purpose="sample_review", prompt=parts, schema=_Review, system=REVIEW_SYSTEM)  # type: ignore[arg-type]
    return GeminiSampleReview(**result.model_dump(), provenance=llm.provenance())


def review_passes(review: GeminiSampleReview | None) -> bool | None:
    if review is None:
        return None
    return review.matches_category and review.in_intended_region and not review.unintended_changes


__all__ = ["structural_checks", "gemini_review", "review_passes", "LLMError"]
