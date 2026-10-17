"""Synthetic defect generation adapters.

``DefectGenerator`` is the only interface the rest of the platform uses, so the generation model can change
without touching specifications, QA, datasets or training:

* ``ImagenInpaintGenerator`` — Google Cloud: Imagen editing on Vertex AI (mask-based inpainting insertion).
* ``ProceduralDefectGenerator`` — local, classical image synthesis of the generic defect taxonomy (cracks,
  scratches, discolouration, contamination, dents/deformation, missing/excess material, marking defects). It is
  a development and benchmarking adapter, always labelled ``local_rules``; it never claims photorealism.

Both return the generated image plus the *intended* mask (the requested edit region). The pixels that actually
changed are measured afterwards by image differencing (``quality.py``); neither mask is ground truth.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import cv2
import numpy as np

from ...schemas import DefectVariation, Provenance
from .imaging import ImageError, decode, decode_mask, encode_mask, encode_png


@dataclass
class GenerationRequest:
    category: str
    allowed: np.ndarray  # uint8 mask of where the defect may be placed
    variation: DefectVariation
    description: str = ""  # used by prompt-driven generators
    material: str | None = None
    foreground: np.ndarray | None = None  # part mask, used for edge-related defects


@dataclass
class GenerationOutput:
    image: np.ndarray
    intended_mask: np.ndarray
    params: dict[str, Any] = field(default_factory=dict)


class DefectGenerator(Protocol):
    def provenance(self) -> Provenance: ...

    def generate(self, image: np.ndarray, request: GenerationRequest, rng: np.random.Generator) -> GenerationOutput: ...


class GenerationError(RuntimeError):
    pass


def _uniform(rng: np.random.Generator, lo: float, hi: float) -> float:
    return float(rng.uniform(lo, hi)) if hi > lo else float(lo)


def pick_anchor(allowed: np.ndarray, rng: np.random.Generator, margin: int = 0) -> tuple[int, int]:
    """Uniformly random pixel inside the allowed mask (eroded by ``margin`` when possible)."""
    mask = allowed
    if margin > 0:
        eroded = cv2.erode(allowed, np.ones((2 * margin + 1, 2 * margin + 1), np.uint8))
        if eroded.any():
            mask = eroded
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        raise GenerationError("The allowed placement region is empty")
    i = int(rng.integers(len(xs)))
    return int(xs[i]), int(ys[i])


# ---------------------------------------------------------------------------
# Local procedural adapter
# ---------------------------------------------------------------------------


def _luma(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).astype(np.float32)


def _blend(img: np.ndarray, target: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    a = alpha[..., None].astype(np.float32)
    return np.clip(img.astype(np.float32) * (1 - a) + target.astype(np.float32) * a, 0, 255).astype(np.uint8)


def _blob(shape: tuple[int, int], center: tuple[int, int], radius: float, rng: np.random.Generator,
          irregularity: float = 0.35) -> np.ndarray:
    """Soft irregular blob alpha in [0, 1]."""
    h, w = shape
    n = 18
    angles = np.linspace(0, 2 * np.pi, n, endpoint=False)
    radii = radius * (1 + irregularity * rng.uniform(-1, 1, n))
    pts = np.stack([center[0] + radii * np.cos(angles), center[1] + radii * np.sin(angles)], 1).astype(np.int32)
    m = np.zeros((h, w), np.float32)
    cv2.fillPoly(m, [pts], 1.0)
    k = max(3, int(radius * 0.5) | 1)
    return cv2.GaussianBlur(m, (k, k), 0)


def _polyline(center: tuple[int, int], length: float, rng: np.random.Generator, jitter: float,
              direction: float | None = None) -> np.ndarray:
    steps = max(4, int(length / 6))
    angle = direction if direction is not None else float(rng.uniform(0, 2 * np.pi))
    step = length / steps
    pts = [np.array(center, np.float32)]
    # grow in both directions from the anchor so the anchor lies on the defect
    fwd, bwd = [], []
    for sign, out in ((1, fwd), (-1, bwd)):
        p, a = np.array(center, np.float32), angle
        for _ in range(steps // 2):
            a += float(rng.normal(0, jitter))
            p = p + sign * step * np.array([math.cos(a), math.sin(a)], np.float32)
            out.append(p.copy())
    pts = list(reversed(bwd)) + pts + fwd
    return np.array(pts, np.int32)


def _stroke(shape: tuple[int, int], pts: np.ndarray, width: float) -> np.ndarray:
    m = np.zeros(shape, np.float32)
    cv2.polylines(m, [pts], False, 1.0, thickness=max(1, int(round(width))), lineType=cv2.LINE_AA)
    return cv2.GaussianBlur(m, (3, 3), 0.6)


class ProceduralDefectGenerator:
    """Classical synthesis of generic visual defect types. Deterministic for a given RNG seed."""

    name = "procedural-v1"

    def provenance(self) -> Provenance:
        return Provenance(provider="local_rules", model=self.name)

    def generate(self, image: np.ndarray, request: GenerationRequest, rng: np.random.Generator) -> GenerationOutput:
        h, w = image.shape[:2]
        s = min(h, w)
        v = request.variation
        size = _uniform(rng, v.size_min, v.size_max) * s
        width = max(1.0, _uniform(rng, v.width_min, v.width_max) * s)
        intensity = _uniform(rng, v.intensity_min, v.intensity_max)
        count = int(rng.integers(v.count_min, v.count_max + 1))
        fn = getattr(self, f"_{request.category}", None) or self._discoloration
        out = image.copy()
        footprint = np.zeros((h, w), np.float32)
        anchors = []
        for _ in range(max(1, count)):
            anchor = pick_anchor(request.allowed, rng, margin=int(min(size * 0.15, s * 0.05)))
            anchors.append(anchor)
            out, fp = fn(out, anchor, size, width, intensity, rng, request)
            footprint = np.maximum(footprint, fp)
        intended = (cv2.dilate((footprint > 0.05).astype(np.uint8), np.ones((9, 9), np.uint8)))
        params = {"category": request.category, "size_px": round(size, 1), "width_px": round(width, 2),
                  "intensity": round(intensity, 3), "count": count, "anchors": anchors}
        return GenerationOutput(out, intended, params)

    # -- primitives: each returns (new image, footprint alpha) -----------------------------------------------

    def _crack(self, img, anchor, size, width, intensity, rng, req):
        pts = _polyline(anchor, size, rng, jitter=0.35)
        alpha = _stroke(img.shape[:2], pts, width)
        if rng.random() < 0.5:  # a short branch
            j = int(rng.integers(1, len(pts) - 1))
            branch = _polyline(tuple(pts[j]), size * 0.4, rng, jitter=0.4)
            alpha = np.maximum(alpha, _stroke(img.shape[:2], branch, max(1.0, width * 0.7)))
        dark = (img.astype(np.float32) * 0.15)
        out = _blend(img, dark, alpha * intensity * 1.2)
        # thin light rim on one side (fracture edge catching light)
        rim = np.roll(alpha, 1, axis=0) * (1 - alpha)
        out = _blend(out, np.full_like(img, 235), np.clip(rim * intensity * 0.5, 0, 1))
        return out, np.maximum(alpha, rim)

    def _scratch(self, img, anchor, size, width, intensity, rng, req):
        pts = _polyline(anchor, size, rng, jitter=0.04)
        alpha = _stroke(img.shape[:2], pts, max(1.0, width * 0.6))
        local = _luma(img)[anchor[1], anchor[0]]
        target = np.full_like(img, 230 if local < 128 else 40)  # scratches show as contrast to the surface
        return _blend(img, target, alpha * intensity), alpha

    def _discoloration(self, img, anchor, size, width, intensity, rng, req):
        alpha = _blob(img.shape[:2], anchor, size * 0.35, rng, 0.45)
        tint = np.array(rng.choice([[60, 35, 20], [25, 20, 15], [120, 90, 40]]), np.float32)
        target = np.clip(img.astype(np.float32) * 0.4 + tint, 0, 255)
        return _blend(img, target, alpha * intensity), alpha

    def _contamination(self, img, anchor, size, width, intensity, rng, req):
        h, w = img.shape[:2]
        alpha = np.zeros((h, w), np.float32)
        for _ in range(int(rng.integers(1, 5))):
            dx, dy = rng.normal(0, size * 0.25, 2)
            c = (int(np.clip(anchor[0] + dx, 0, w - 1)), int(np.clip(anchor[1] + dy, 0, h - 1)))
            alpha = np.maximum(alpha, _blob((h, w), c, max(2.0, size * _uniform(rng, 0.04, 0.12)), rng, 0.5))
        target = np.full_like(img, int(rng.integers(10, 60)))
        return _blend(img, target, alpha * min(1.0, intensity * 1.4)), alpha

    def _deformation(self, img, anchor, size, width, intensity, rng, req):
        """Dent / poke: local radial displacement plus shading."""
        h, w = img.shape[:2]
        r = max(4.0, size * 0.3)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        dx, dy = xx - anchor[0], yy - anchor[1]
        d = np.sqrt(dx * dx + dy * dy)
        lin = np.clip(1 - d / r, 0, 1)
        fall = lin ** 2
        k = intensity * 0.6
        map_x = xx + dx * fall * k
        map_y = yy + dy * fall * k
        warped = cv2.remap(img, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        # a dent reads through shading: one flank in shadow, the other catching light, darker floor
        angle = float(rng.uniform(0, 2 * np.pi))
        shade = np.sin(np.pi * lin) * np.cos(np.arctan2(dy, dx) - angle)
        gain = 1 - 0.9 * intensity * shade - 0.25 * intensity * fall
        lifted = warped.astype(np.float32) * gain[..., None] + (shade < 0)[..., None] * (-shade[..., None]) * 60 * intensity
        out = np.clip(lifted, 0, 255).astype(np.uint8)
        return out, lin

    def _missing_material(self, img, anchor, size, width, intensity, rng, req):
        """Chip / hole: material replaced by the background (at part edges) or a dark cavity."""
        alpha = _blob(img.shape[:2], anchor, size * 0.3, rng, 0.5)
        fg = req.foreground if req.foreground is not None else np.ones(img.shape[:2], np.uint8)
        bg_pixels = img[fg == 0]
        bg = np.median(bg_pixels, axis=0) if len(bg_pixels) > 100 else np.array([20, 20, 20])
        target = np.broadcast_to(bg.astype(np.float32), img.shape)
        return _blend(img, target, np.clip(alpha * 1.3, 0, 1)), alpha

    def _excess_material(self, img, anchor, size, width, intensity, rng, req):
        """Flash / burr: a protrusion in the local part colour."""
        alpha = _blob(img.shape[:2], anchor, size * 0.25, rng, 0.6)
        colour = img[anchor[1], anchor[0]].astype(np.float32)
        target = np.broadcast_to(np.clip(colour * 0.9, 0, 255), img.shape)
        return _blend(img, target, np.clip(alpha * 1.2, 0, 1)), alpha

    def _marking(self, img, anchor, size, width, intensity, rng, req):
        """Faulty marking / imprint: part of the print is removed or smeared."""
        h, w = img.shape[:2]
        alpha = _blob((h, w), anchor, size * 0.6, rng, 0.3)
        region = (alpha > 0.3).astype(np.uint8)
        # print = pixels whose colour differs from the local surface colour (luminance alone misses
        # light-on-colour prints); threshold relative to the strongest contrast in the region
        lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB).astype(np.float32)
        local = cv2.medianBlur(cv2.cvtColor(img, cv2.COLOR_RGB2LAB), 31).astype(np.float32)
        dist = np.linalg.norm(lab - local, axis=2)
        inside = dist[region > 0]
        cut = max(10.0, 0.3 * float(np.percentile(inside, 99))) if inside.size else 1e9
        printed = ((dist > cut) & (region > 0)).astype(np.uint8)
        if printed.sum() < 10:
            return self._discoloration(img, anchor, size * 0.6, width, intensity * 0.6, rng, req)
        printed = cv2.dilate(printed, np.ones((5, 5), np.uint8))
        repaired = cv2.inpaint(img, printed, 5, cv2.INPAINT_TELEA)
        a = printed.astype(np.float32) * min(1.0, 0.6 + intensity)
        return _blend(img, repaired, a), a

    # aliases for frequent wording
    _misassembly = _missing_material
    _other = _discoloration


# ---------------------------------------------------------------------------
# Google Cloud adapter: Imagen editing on Vertex AI
# ---------------------------------------------------------------------------


IMAGEN_PROMPT = ("Photorealistic close-up of a manufactured part. Inside the masked area only, add a {category} "
                 "defect: {description}. Material: {material}. Keep lighting, colour and everything outside the mask "
                 "unchanged. No text, no labels.")


class ImagenInpaintGenerator:
    """Imagen mask-based inpainting (EDIT_MODE_INPAINT_INSERTION with a user-provided mask).

    Note (verified 2026-10-17): ``edit_image`` is deprecated in google-genai 2.31 in favour of Gemini image
    models, and Imagen capability models were not available to the project used. ``GeminiImageEditGenerator``
    is the default Google adapter; this one remains for projects that still have Imagen access.

    The intended mask is an ellipse / stroke region placed inside the approved region with the spec's size
    bounds. The model may change pixels outside it or produce a defect of a different shape; that is measured
    by the quality gate, never assumed away.
    """

    def __init__(self, client: Any, model: str, timeout_s: float = 90.0, max_retries: int = 2):
        self.client = client  # google.genai.Client(vertexai=True, ...)
        self.model = model
        self.timeout_s = timeout_s
        self.max_retries = max_retries

    def provenance(self) -> Provenance:
        return Provenance(provider="imagen", model=self.model)

    def _mask(self, shape, request: GenerationRequest, rng) -> tuple[np.ndarray, dict]:
        h, w = shape
        s = min(h, w)
        v = request.variation
        size = _uniform(rng, v.size_min, v.size_max) * s
        anchor = pick_anchor(request.allowed, rng, margin=int(size * 0.2))
        m = np.zeros((h, w), np.uint8)
        if request.category in ("crack", "scratch"):
            pts = _polyline(anchor, size, rng, jitter=0.3 if request.category == "crack" else 0.04)
            cv2.polylines(m, [pts], False, 1, thickness=max(6, int(s * 0.03)))
        else:
            axes = (max(4, int(size * 0.4)), max(4, int(size * _uniform(rng, 0.2, 0.4))))
            cv2.ellipse(m, anchor, axes, float(rng.uniform(0, 180)), 0, 360, 1, -1)
        return m, {"anchor": anchor, "size_px": round(size, 1)}

    def generate(self, image: np.ndarray, request: GenerationRequest, rng: np.random.Generator) -> GenerationOutput:
        from google.genai import types

        mask, params = self._mask(image.shape[:2], request, rng)
        prompt = IMAGEN_PROMPT.format(category=request.category.replace("_", " "),
                                      description=request.description or request.category,
                                      material=request.material or "as shown")
        seed = int(rng.integers(1, 2**31 - 1))
        raw = types.RawReferenceImage(reference_id=1, reference_image=types.Image(image_bytes=encode_png(image),
                                                                                    mime_type="image/png"))
        mref = types.MaskReferenceImage(
            reference_id=2, reference_image=types.Image(image_bytes=encode_mask(mask), mime_type="image/png"),
            config=types.MaskReferenceConfig(mask_mode=types.MaskReferenceMode.MASK_MODE_USER_PROVIDED,
                                             mask_dilation=0.0))
        config = types.EditImageConfig(edit_mode=types.EditMode.EDIT_MODE_INPAINT_INSERTION, number_of_images=1,
                                       seed=seed, add_watermark=False, output_mime_type="image/png")
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                started = time.perf_counter()
                resp = self.client.models.edit_image(model=self.model, prompt=prompt, reference_images=[raw, mref],
                                                     config=config)
                if not resp.generated_images:
                    raise GenerationError("Imagen returned no image (possibly filtered)")
                out = decode(resp.generated_images[0].image.image_bytes)
                resized = out.shape[:2] != image.shape[:2]
                if resized:  # Imagen may return a different resolution; bring it back to the source grid
                    out = cv2.resize(out, (image.shape[1], image.shape[0]), interpolation=cv2.INTER_AREA)
                params.update({"prompt": prompt, "seed": seed, "resized_to_source": resized,
                               "latency_ms": int((time.perf_counter() - started) * 1000)})
                return GenerationOutput(out, mask, params)
            except (GenerationError, ImageError) as exc:
                last = exc
                break
            except Exception as exc:  # network / quota / permission
                last = exc
                code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
                if code in (400, 401, 403, 404):
                    break
                time.sleep(min(2 ** attempt, 8))
        raise GenerationError(f"Imagen edit failed: {type(last).__name__}: {str(last)[:200]}")


# ---------------------------------------------------------------------------
# Google Cloud adapter: Gemini image models on Vertex AI (generate_content with image input)
# ---------------------------------------------------------------------------


GEMINI_EDIT_PROMPT = (
    "You are editing a product inspection photograph of a manufactured part for a defect-detection training set. "
    "Image 1 is the photograph. Image 2 is a mask of the same size: white marks the area to edit. Add one clearly "
    "visible, realistic {category} defect ({description}) on the part surface, located {where}. Material: "
    "{material}. The defect must be noticeable to an inspector at full resolution. Keep the camera framing, "
    "lighting, colours, background and everything outside that area unchanged. Do not add text, labels, arrows or "
    "markers. Return only the edited photograph at the same framing.")


def describe_region(mask: np.ndarray) -> str:
    """Plain-language location of a mask (image models follow written locations better than a mask image)."""
    ys, xs = np.nonzero(mask)
    h, w = mask.shape
    cx, cy = xs.mean() / w, ys.mean() / h
    horiz = "left" if cx < 0.33 else "right" if cx > 0.67 else "centre"
    vert = "upper" if cy < 0.33 else "lower" if cy > 0.67 else "middle"
    return (f"in the {vert} {horiz} of the image, centred at about {cx:.0%} from the left edge and {cy:.0%} from the "
            f"top edge, spanning about {(xs.max() - xs.min()) / w:.0%} of the image width")


class GeminiImageEditGenerator:
    """Synthetic defect editing with a Gemini image model (e.g. gemini-2.5-flash-image) on Vertex AI.

    Gemini image models take the photograph, a region image and an instruction, but have no hard mask parameter.
    Foundry therefore (1) measures how much the model changed OUTSIDE the requested region and records it, then
    (2) composites the edit into the source inside the dilated, feathered intended region only. The measured
    pre-composite leakage is a quality signal; the quality gate still measures the final changed pixels.
    """

    def __init__(self, client: Any, model: str, timeout_s: float = 120.0, max_retries: int = 2,
                 max_rate_limit_retries: int = 6, rate_limit_wait_s: float = 15.0):
        self.client = client
        self.model = model
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.max_rate_limit_retries = max_rate_limit_retries
        self.rate_limit_wait_s = rate_limit_wait_s
        self._imagen_mask = ImagenInpaintGenerator(client, model)  # reuse the region-shaped mask construction

    def provenance(self) -> Provenance:
        return Provenance(provider="gemini", model=self.model)

    def generate(self, image: np.ndarray, request: GenerationRequest, rng: np.random.Generator) -> GenerationOutput:
        from google.genai import types

        mask, params = self._imagen_mask._mask(image.shape[:2], request, rng)
        prompt = GEMINI_EDIT_PROMPT.format(category=request.category.replace("_", " "),
                                           description=request.description or request.category,
                                           material=request.material or "as shown", where=describe_region(mask))
        seed = int(rng.integers(1, 2**31 - 1))
        contents = [types.Part.from_text(text=prompt),
                    types.Part.from_bytes(data=encode_png(image), mime_type="image/png"),
                    types.Part.from_bytes(data=encode_mask(mask), mime_type="image/png")]
        config = types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"], seed=seed, temperature=0.4)
        last: Exception | None = None
        attempt, rate_limited = 0, 0
        while attempt <= self.max_retries:
            try:
                started = time.perf_counter()
                resp = self.client.models.generate_content(model=self.model, contents=contents, config=config)
                data = None
                for cand in resp.candidates or []:
                    for part in (cand.content.parts if cand.content else None) or []:
                        if part.inline_data is not None and (part.inline_data.mime_type or "").startswith("image/"):
                            data = part.inline_data.data
                if data is None:
                    raise GenerationError("Gemini returned no image (possibly filtered)")
                raw = decode(data)
                resized = raw.shape[:2] != image.shape[:2]
                if resized:
                    raw = cv2.resize(raw, (image.shape[1], image.shape[0]), interpolation=cv2.INTER_AREA)
                region = cv2.dilate(mask, np.ones((9, 9), np.uint8))
                diff = np.abs(raw.astype(np.int16) - image.astype(np.int16)).max(axis=2) > 18
                outside = float((diff & (region == 0)).sum()) / max(1, int((region == 0).sum()))
                alpha = cv2.GaussianBlur(region.astype(np.float32), (7, 7), 2)[..., None]
                out = np.clip(image * (1 - alpha) + raw * alpha, 0, 255).astype(np.uint8)
                params.update({"prompt": prompt, "seed": seed, "resized_to_source": resized,
                               "composited_to_region": True, "pre_composite_outside_change": round(outside, 4),
                               "latency_ms": int((time.perf_counter() - started) * 1000),
                               "usage_tokens": getattr(resp.usage_metadata, "total_token_count", None),
                               "rate_limit_retries": rate_limited})
                return GenerationOutput(out, mask, params)
            except (GenerationError, ImageError) as exc:
                last = exc
                break
            except Exception as exc:  # network / quota / permission
                last = exc
                code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
                if code in (400, 401, 403, 404):
                    break
                if code == 429 and rate_limited < self.max_rate_limit_retries:
                    # Per-minute quota: wait it out instead of burning the ordinary retries.
                    rate_limited += 1
                    time.sleep(min(self.rate_limit_wait_s * rate_limited, 60))
                    continue
                attempt += 1
                time.sleep(min(2 ** attempt, 8))
        raise GenerationError(f"Gemini image edit failed: {type(last).__name__}: {str(last)[:200]}")


def decode_mask_bytes(data: bytes, shape: tuple[int, int]) -> np.ndarray:
    return decode_mask(data, shape)
