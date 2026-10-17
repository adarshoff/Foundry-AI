"""Deterministic image utilities: decoding, region masks, foreground, differencing and perceptual hashing."""

from __future__ import annotations

import io

import cv2
import numpy as np
from PIL import Image

MAX_PIXELS = 40_000_000  # decompression-bomb guard for uploaded images


class ImageError(ValueError):
    pass


def decode(data: bytes) -> np.ndarray:
    """Bytes -> RGB uint8 array. Rejects corrupt, truncated or oversized files."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > MAX_PIXELS:
                raise ImageError("Image is too large")
            im.load()
            return np.asarray(im.convert("RGB"), dtype=np.uint8).copy()
    except ImageError:
        raise
    except Exception as exc:
        raise ImageError(f"Unreadable image: {type(exc).__name__}") from exc


def encode_png(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def decode_mask(data: bytes, shape: tuple[int, int] | None = None) -> np.ndarray:
    m = np.asarray(Image.open(io.BytesIO(data)).convert("L"))
    if shape is not None and m.shape != shape:
        m = cv2.resize(m, (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST)
    return (m > 127).astype(np.uint8)


def encode_mask(mask: np.ndarray) -> bytes:
    return encode_png((mask > 0).astype(np.uint8) * 255)


def polygon_mask(polygon: list[tuple[float, float]], shape: tuple[int, int]) -> np.ndarray:
    h, w = shape
    pts = np.array([[round(x * (w - 1)), round(y * (h - 1))] for x, y in polygon], dtype=np.int32)
    mask = np.zeros((h, w), np.uint8)
    if len(pts) >= 3:
        cv2.fillPoly(mask, [pts], 1)
    return mask


def foreground_mask(img: np.ndarray) -> np.ndarray:
    """Part-vs-background segmentation by Otsu thresholding on the colour distance to the border colour.

    Generic for fixture images with a uniform background; returns all-ones when no separation is found.
    """
    small = cv2.resize(img, (256, 256), interpolation=cv2.INTER_AREA).astype(np.float32)
    border = np.concatenate([small[:4].reshape(-1, 3), small[-4:].reshape(-1, 3),
                             small[:, :4].reshape(-1, 3), small[:, -4:].reshape(-1, 3)])
    bg = np.median(border, axis=0)
    dist = np.linalg.norm(small - bg, axis=2)
    dist8 = np.clip(dist / max(dist.max(), 1e-6) * 255, 0, 255).astype(np.uint8)
    _, fg = cv2.threshold(dist8, 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    if n <= 1:
        return np.ones(img.shape[:2], np.uint8)
    largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    fg = (labels == largest).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    if fg.mean() < 0.01 or fg.mean() > 0.98:
        return np.ones(img.shape[:2], np.uint8)
    return cv2.resize(fg, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_NEAREST)


def diff_mask(before: np.ndarray, after: np.ndarray, threshold: int = 18, min_area: int = 6) -> np.ndarray:
    """Pixels that actually changed between the source and the generated image (cleaned)."""
    if before.shape != after.shape:
        raise ImageError("Generated image dimensions differ from the source image")
    d = np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2)
    m = (d > threshold).astype(np.uint8)
    # no opening: it would erase 1-2 px hairline cracks; isolated noise is removed by the area filter below
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(m)
    keep = np.zeros_like(m)
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] >= min_area:
            keep[labels == i] = 1
    return keep


def phash(img: np.ndarray) -> int:
    """64-bit DCT perceptual hash for near-duplicate detection."""
    g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if img.ndim == 3 else img
    small = cv2.resize(g, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    dct = cv2.dct(small)[:8, :8]
    bits = (dct > np.median(dct)).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def signature(img: np.ndarray) -> np.ndarray:
    """64x64 grayscale thumbnail used for duplicate detection between images of a fixtured part.

    Perceptual hashes are unsuitable there: every image of an aligned part in the same fixture has (nearly) the
    same hash. Distinct physical parts differ by > ~1 grey level mean absolute difference at this size.
    """
    g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if img.ndim == 3 else img
    return cv2.resize(g, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)


DUPLICATE_MAD = 0.5


def is_duplicate(sig_a: np.ndarray, sig_b: np.ndarray) -> bool:
    return float(np.abs(sig_a - sig_b).mean()) < DUPLICATE_MAD


def mask_iou(a: np.ndarray, b: np.ndarray) -> float:
    union = int((a | b).sum())
    return int((a & b).sum()) / union if union else 0.0


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def ssim_gray(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> float:
    """Mean SSIM (grayscale), optionally restricted to ``mask`` pixels."""
    ga = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY).astype(np.float64)
    gb = cv2.cvtColor(b, cv2.COLOR_RGB2GRAY).astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu_a, mu_b = cv2.GaussianBlur(ga, (7, 7), 1.5), cv2.GaussianBlur(gb, (7, 7), 1.5)
    va = cv2.GaussianBlur(ga * ga, (7, 7), 1.5) - mu_a ** 2
    vb = cv2.GaussianBlur(gb * gb, (7, 7), 1.5) - mu_b ** 2
    cov = cv2.GaussianBlur(ga * gb, (7, 7), 1.5) - mu_a * mu_b
    s = ((2 * mu_a * mu_b + c1) * (2 * cov + c2)) / ((mu_a ** 2 + mu_b ** 2 + c1) * (va + vb + c2))
    if mask is not None and mask.any():
        return float(s[mask > 0].mean())
    return float(s.mean())
