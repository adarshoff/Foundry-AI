"""Visual inspection models on a shared frozen backbone.

All approaches use the same ImageNet ResNet-18 patch features (layer2 + layer3, 3x3 local aggregation, 32x32 grid
at 256 px input), so a comparison isolates the effect of the *training data*:

* ``PatchCoreModel`` (approach "normal_only"): memory bank of normal patch features (greedy k-center coreset);
  patch anomaly score = distance to the nearest normal patch.
* ``PatchClassifierModel`` (synthetic approaches): a small 1x1-conv head trained with BCE on normal patches
  (label 0) and synthetic-defect patches (label 1, from the measured *actual* change mask).

Both produce an anomaly map (upsampled + smoothed) and an image score (map maximum). The decision threshold is
chosen on held-out *normal validation* images only, at a configured quantile, identically for every approach.
"""

from __future__ import annotations

import hashlib
import io
import json
import time
from dataclasses import asdict, dataclass
from typing import Callable, Iterable

import cv2
import numpy as np

DEFAULT_SIZE = 256


@dataclass
class ModelConfig:
    image_size: int = DEFAULT_SIZE
    backbone: str = "resnet18_imagenet"
    layers: tuple[str, ...] = ("layer2", "layer3")
    coreset_ratio: float = 0.01  # PatchCore reports strong results at 1 %
    coreset_max: int = 20000
    head_hidden: int = 128
    epochs: int = 25
    lr: float = 1e-3
    batch_patches: int = 8192
    pos_patch_fraction: float = 0.15  # patch counts as defective when >= this fraction of it changed
    threshold_quantile: float = 0.95  # on validation normals => ~5 % target false-reject rate
    smooth_sigma: float = 4.0

    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:16]


ProgressFn = Callable[[str, float], None]


def _torch():
    import torch

    return torch


_backbone_cache: dict[str, object] = {}


class FeatureExtractor:
    """Frozen ResNet-18; returns (N, 384, 32, 32) locally aggregated patch features."""

    MEAN = np.array([0.485, 0.456, 0.406], np.float32)
    STD = np.array([0.229, 0.224, 0.225], np.float32)

    def __init__(self, config: ModelConfig, weights_dir: str | None = None):
        torch = _torch()
        import torchvision

        self.config = config
        key = config.backbone
        if key not in _backbone_cache:
            if weights_dir:
                torch.hub.set_dir(weights_dir)
            if key == "resnet18_untrained":
                # Offline, deterministic backbone for automated tests and smoke runs only (no pretrained weights).
                torch.manual_seed(0)
                net = torchvision.models.resnet18(weights=None)
            else:
                net = torchvision.models.resnet18(weights=torchvision.models.ResNet18_Weights.IMAGENET1K_V1)
            net.eval()
            _backbone_cache[key] = net
        self.net = _backbone_cache[key]
        torch.set_grad_enabled(False)

    def preprocess(self, images: Iterable[np.ndarray]):
        torch = _torch()
        s = self.config.image_size
        arr = np.stack([cv2.resize(im, (s, s), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
                        for im in images])
        arr = (arr - self.MEAN) / self.STD
        return torch.from_numpy(arr.transpose(0, 3, 1, 2).copy())

    def __call__(self, images: list[np.ndarray], batch: int = 16):
        torch = _torch()
        import torch.nn.functional as F

        outs = []
        n = self.net
        for i in range(0, len(images), batch):
            x = self.preprocess(images[i:i + batch])
            with torch.no_grad():
                x = n.maxpool(n.relu(n.bn1(n.conv1(x))))
                l2 = n.layer2(n.layer1(x))
                l3 = n.layer3(l2)
                f2 = F.avg_pool2d(l2, 3, 1, 1)
                f3 = F.interpolate(F.avg_pool2d(l3, 3, 1, 1), size=f2.shape[-2:], mode="bilinear",
                                   align_corners=False)
                outs.append(torch.cat([f2, f3], 1))
        return torch.cat(outs, 0)


def _to_map(patch_scores, image_shape: tuple[int, int], sigma: float) -> np.ndarray:
    m = cv2.resize(patch_scores.astype(np.float32), (image_shape[1], image_shape[0]), interpolation=cv2.INTER_LINEAR)
    k = int(sigma * 4) | 1
    return cv2.GaussianBlur(m, (k, k), sigma)


def _greedy_coreset(feats, n_select: int, seed: int):
    """Greedy k-center selection on a random projection (PatchCore)."""
    torch = _torch()
    g = torch.Generator().manual_seed(seed)
    n = feats.shape[0]
    if n_select >= n:
        return torch.arange(n)
    proj = torch.randn(feats.shape[1], 128, generator=g) / 128 ** 0.5
    z = feats @ proj
    sq = (z * z).sum(1)
    first = int(torch.randint(n, (1,), generator=g))
    selected = [first]
    # squared distances via |a|^2 + |b|^2 - 2ab (one mat-vec per step; argmax is unchanged by squaring)
    min_d = sq + sq[first] - 2 * (z @ z[first])
    for _ in range(n_select - 1):
        idx = int(torch.argmax(min_d))
        selected.append(idx)
        min_d = torch.minimum(min_d, sq + sq[idx] - 2 * (z @ z[idx]))
    return torch.tensor(selected)


class InspectionModelBase:
    method = "base"

    def __init__(self, config: ModelConfig, extractor: FeatureExtractor):
        self.config = config
        self.extractor = extractor
        self.threshold: float | None = None

    def patch_scores(self, feats) -> np.ndarray:  # (N, 32, 32)
        raise NotImplementedError

    def predict(self, images: list[np.ndarray]) -> tuple[np.ndarray, list[np.ndarray], float]:
        """Returns (image scores, anomaly maps at a reduced resolution, mean latency ms per image)."""
        started = time.perf_counter()
        feats = self.extractor(images)
        ps = self.patch_scores(feats)
        s = self.config.image_size
        maps = [_to_map(p, (s, s), self.config.smooth_sigma) for p in ps]
        scores = np.array([float(m.max()) for m in maps])
        latency = (time.perf_counter() - started) * 1000 / max(1, len(images))
        return scores, maps, latency

    def calibrate(self, val_normal_images: list[np.ndarray]) -> dict:
        scores, _, _ = self.predict(val_normal_images)
        q = self.config.threshold_quantile
        self.threshold = float(np.quantile(scores, q))
        return {"threshold": self.threshold, "rule": f"quantile {q} of {len(scores)} validation normal scores",
                "val_normal_scores": [round(float(x), 5) for x in scores]}

    def save(self) -> bytes:
        torch = _torch()
        buf = io.BytesIO()
        torch.save({"method": self.method, "config": asdict(self.config), "threshold": self.threshold,
                    "state": self._state()}, buf)
        return buf.getvalue()

    def _state(self) -> dict:
        raise NotImplementedError


class PatchCoreModel(InspectionModelBase):
    method = "patchcore_resnet18"

    def fit(self, normal_images: list[np.ndarray], seed: int, progress: ProgressFn | None = None) -> dict:
        torch = _torch()
        feats = []
        for i in range(0, len(normal_images), 16):
            feats.append(self.extractor(normal_images[i:i + 16]))
            if progress:
                progress("Extracting normal patch features", 0.1 + 0.5 * i / max(1, len(normal_images)))
        f = torch.cat(feats, 0)
        bank = f.permute(0, 2, 3, 1).reshape(-1, f.shape[1])
        n_select = min(self.config.coreset_max, max(1000, int(bank.shape[0] * self.config.coreset_ratio)))
        if progress:
            progress(f"Coreset selection ({n_select} of {bank.shape[0]} patches)", 0.65)
        idx = _greedy_coreset(bank, n_select, seed)
        self.bank = bank[idx].contiguous()
        return {"memory_bank": int(self.bank.shape[0]), "normal_images": len(normal_images)}

    def patch_scores(self, feats) -> np.ndarray:
        torch = _torch()
        n, c, h, w = feats.shape
        q = feats.permute(0, 2, 3, 1).reshape(-1, c)
        out = []
        for i in range(0, q.shape[0], 4096):
            out.append(torch.cdist(q[i:i + 4096], self.bank).min(1).values)
        return torch.cat(out).reshape(n, h, w).numpy()

    def _state(self) -> dict:
        return {"bank": self.bank}

    def load_state(self, state: dict) -> None:
        self.bank = state["bank"]


class PatchClassifierModel(InspectionModelBase):
    method = "patch_classifier_resnet18"

    def _head(self, channels: int):
        torch = _torch()
        return torch.nn.Sequential(torch.nn.Conv2d(channels, self.config.head_hidden, 1), torch.nn.ReLU(),
                                   torch.nn.Conv2d(self.config.head_hidden, 1, 1))

    def fit(self, images: list[np.ndarray], masks: list[np.ndarray | None], seed: int,
            progress: ProgressFn | None = None) -> dict:
        """``masks[i]`` is the defect mask of image i (None / empty for normal images)."""
        torch = _torch()
        torch.manual_seed(seed)
        rng = np.random.default_rng(seed)
        feats = []
        for i in range(0, len(images), 16):
            feats.append(self.extractor(images[i:i + 16]))
            if progress:
                progress("Extracting patch features", 0.05 + 0.45 * i / max(1, len(images)))
        f = torch.cat(feats, 0)
        del feats
        n, c, gh, gw = f.shape
        labels = np.zeros((n, gh, gw), np.float32)
        weights = np.ones((n, gh, gw), np.float32)
        for i, m in enumerate(masks):
            if m is None or not m.any():
                continue
            frac = cv2.resize(m.astype(np.float32), (gw, gh), interpolation=cv2.INTER_AREA)
            labels[i] = (frac >= self.config.pos_patch_fraction).astype(np.float32)
            weights[i][(frac > 0) & (frac < self.config.pos_patch_fraction)] = 0.0  # ambiguous border patches
        x = f.permute(0, 2, 3, 1).reshape(-1, c)
        del f
        y = torch.from_numpy(labels.reshape(-1))
        wt = torch.from_numpy(weights.reshape(-1))
        keep = wt > 0
        x, y = x[keep], y[keep]
        pos = float(y.sum())
        if pos == 0:
            raise ValueError("Training data contains no defect patches")
        pos_weight = torch.tensor((len(y) - pos) / pos)
        self.head = self._head(c)
        opt = torch.optim.Adam(self.head.parameters(), lr=self.config.lr)
        loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=pos_weight)
        torch.set_grad_enabled(True)
        bs = self.config.batch_patches
        history = []
        for epoch in range(self.config.epochs):
            perm = torch.from_numpy(rng.permutation(len(y)))
            total = 0.0
            for i in range(0, len(y), bs):
                b = perm[i:i + bs]
                logits = self.head(x[b].unsqueeze(-1).unsqueeze(-1)).flatten()
                loss = loss_fn(logits, y[b])
                opt.zero_grad()
                loss.backward()
                opt.step()
                total += loss.item() * len(b)
            history.append(round(total / len(y), 5))
            if progress:
                progress(f"Training head, epoch {epoch + 1}/{self.config.epochs}", 0.5 + 0.4 * (epoch + 1) / self.config.epochs)
        torch.set_grad_enabled(False)
        self.head.eval()
        return {"patches": int(len(y)), "positive_patches": int(pos), "loss_history": history,
                "images": n, "defect_images": int(sum(1 for m in masks if m is not None and m.any()))}

    def patch_scores(self, feats) -> np.ndarray:
        torch = _torch()
        with torch.no_grad():
            return torch.sigmoid(self.head(feats)).squeeze(1).numpy()

    def _state(self) -> dict:
        return {"head": self.head.state_dict()}

    def load_state(self, state: dict) -> None:
        self.head = self._head(384)
        self.head.load_state_dict(state["head"])
        self.head.eval()


class FusedModel(InspectionModelBase):
    """Normal-model detector adapted with synthetic defects.

    Patch score = z(PatchCore distance) + z(classifier logit), each standardised with the mean / SD of its patch
    scores on validation NORMAL images. Equal, fixed weights (pre-specified, never tuned on defect data).
    """

    method = "fused_patchcore_classifier"

    def __init__(self, config: ModelConfig, extractor: FeatureExtractor):
        super().__init__(config, extractor)
        self.pc: PatchCoreModel | None = None
        self.head_model: PatchClassifierModel | None = None
        self.stats = {"pc_mu": 0.0, "pc_sd": 1.0, "cl_mu": 0.0, "cl_sd": 1.0}

    def fit_from(self, pc: PatchCoreModel, head: PatchClassifierModel, val_normal_images: list[np.ndarray]) -> dict:
        self.pc, self.head_model = pc, head
        feats = self.extractor(val_normal_images)
        a = pc.patch_scores(feats).ravel()
        b = self._logits(feats).ravel()
        self.stats = {"pc_mu": float(a.mean()), "pc_sd": float(a.std() + 1e-6),
                      "cl_mu": float(b.mean()), "cl_sd": float(b.std() + 1e-6)}
        return {"fusion": "z(patchcore) + z(classifier logit), standardised on validation normals", **self.stats}

    def _logits(self, feats) -> np.ndarray:
        torch = _torch()
        with torch.no_grad():
            return self.head_model.head(feats).squeeze(1).numpy()  # type: ignore[union-attr]

    def patch_scores(self, feats) -> np.ndarray:
        s = self.stats
        a = (self.pc.patch_scores(feats) - s["pc_mu"]) / s["pc_sd"]  # type: ignore[union-attr]
        b = (self._logits(feats) - s["cl_mu"]) / s["cl_sd"]
        return a + b

    def _state(self) -> dict:
        return {"bank": self.pc.bank, "head": self.head_model.head.state_dict(), "stats": self.stats}  # type: ignore[union-attr]

    def load_state(self, state: dict) -> None:
        self.pc = PatchCoreModel(self.config, self.extractor)
        self.pc.load_state(state)
        self.head_model = PatchClassifierModel(self.config, self.extractor)
        self.head_model.load_state(state)
        self.stats = state["stats"]


METHODS = {m.method: m for m in (PatchCoreModel, PatchClassifierModel, FusedModel)}


def load_model(data: bytes, extractor_factory: Callable[[ModelConfig], FeatureExtractor]) -> InspectionModelBase:
    torch = _torch()
    blob = torch.load(io.BytesIO(data), weights_only=False)
    cfg = blob["config"]
    config = ModelConfig(**{k: tuple(v) if k == "layers" else v for k, v in cfg.items()})
    model = METHODS[blob["method"]](config, extractor_factory(config))
    model.load_state(blob["state"])
    model.threshold = blob["threshold"]
    return model


__all__ = ["ModelConfig", "FeatureExtractor", "PatchCoreModel", "PatchClassifierModel", "FusedModel", "load_model"]
