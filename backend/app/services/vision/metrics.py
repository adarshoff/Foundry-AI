"""Inspection metrics with uncertainty. Pure functions over measured scores; nothing is estimated or assumed."""

from __future__ import annotations

import math

import numpy as np


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95 % Wilson score interval for a binomial proportion."""
    if n == 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4))


def auroc(labels: np.ndarray, scores: np.ndarray) -> float | None:
    labels = np.asarray(labels)
    if labels.min() == labels.max():
        return None
    from sklearn.metrics import roc_auc_score

    return float(roc_auc_score(labels, scores))


def bootstrap_auroc(labels: np.ndarray, scores: np.ndarray, n: int = 1000, seed: int = 0) -> tuple[float, float] | None:
    rng = np.random.default_rng(seed)
    labels, scores = np.asarray(labels), np.asarray(scores)
    vals = []
    for _ in range(n):
        idx = rng.integers(0, len(labels), len(labels))
        a = auroc(labels[idx], scores[idx])
        if a is not None:
            vals.append(a)
    if not vals:
        return None
    return (round(float(np.percentile(vals, 2.5)), 4), round(float(np.percentile(vals, 97.5)), 4))


def detection_metrics(labels: np.ndarray, scores: np.ndarray, threshold: float, categories: list[str | None]) -> dict:
    """Image-level metrics at a fixed threshold, plus per-category recall."""
    labels = np.asarray(labels).astype(int)
    pred = (np.asarray(scores) >= threshold).astype(int)
    tp = int(((pred == 1) & (labels == 1)).sum())
    fn = int(((pred == 0) & (labels == 1)).sum())
    fp = int(((pred == 1) & (labels == 0)).sum())
    tn = int(((pred == 0) & (labels == 0)).sum())
    pos, neg = tp + fn, fp + tn
    per_cat: dict[str, dict] = {}
    for cat in sorted({c for c in categories if c}):
        idx = [i for i, c in enumerate(categories) if c == cat]
        k = int(pred[idx].sum())
        per_cat[cat] = {"n": len(idx), "detected": k, "recall": round(k / len(idx), 4) if idx else None,
                        "recall_ci95": wilson(k, len(idx)), "false_negatives": len(idx) - k}
    a = auroc(labels, scores)
    return {
        "n_defect": pos, "n_normal": neg, "tp": tp, "fn": fn, "fp": fp, "tn": tn,
        "recall": round(tp / pos, 4) if pos else None, "recall_ci95": wilson(tp, pos),
        "precision": round(tp / (tp + fp), 4) if tp + fp else None, "precision_ci95": wilson(tp, tp + fp),
        "false_reject_rate": round(fp / neg, 4) if neg else None, "false_reject_ci95": wilson(fp, neg),
        "false_negatives": fn,
        "image_auroc": round(a, 4) if a is not None else None,
        "image_auroc_ci95": bootstrap_auroc(labels, scores),
        "per_category": per_cat,
    }


def pixel_auroc(maps: list[np.ndarray], masks: list[np.ndarray | None], size: int = 128, max_pixels: int = 3_000_000,
                seed: int = 0) -> float | None:
    """Pixel-level AUROC over all test images that have a ground-truth mask (normals = all-zero masks)."""
    import cv2

    ys, ss = [], []
    for m, gt in zip(maps, masks):
        if gt is None:
            continue
        ss.append(cv2.resize(m, (size, size), interpolation=cv2.INTER_AREA).ravel())
        ys.append(cv2.resize(gt.astype(np.uint8), (size, size), interpolation=cv2.INTER_NEAREST).ravel())
    if not ys:
        return None
    y, s = np.concatenate(ys), np.concatenate(ss)
    if len(y) > max_pixels:
        idx = np.random.default_rng(seed).choice(len(y), max_pixels, replace=False)
        y, s = y[idx], s[idx]
    a = auroc(y, s)
    return round(a, 4) if a is not None else None
