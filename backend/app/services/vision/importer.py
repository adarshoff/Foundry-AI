"""Import of a benchmark's image data and its approved vision configuration.

Supported dataset layout ("mvtec"): <root>/train/good/*, <root>/test/<label>/*, <root>/ground_truth/<label>/*_mask.*
"good" test images become normal test images; every other test label becomes a read-only real-defect test image.
Training normals are split train/validation with a fixed seed. Test images are never generation sources or
training data (enforced in generation and dataset construction).
"""

from __future__ import annotations

from pathlib import Path

from ...db import Database
from ...jobs import JobContext
from ...schemas import DefectLabelMapping, FMEARecord, ImageAsset, ImageRegion, ImageView, Project, utcnow
from ...storage import Storage
from ..workflow import record_event
from .workflow import add_image, assign_splits

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp"}


class LocalTree:
    """Read-only view of a dataset folder on local disk."""

    def __init__(self, root: Path):
        self.root = root.resolve()

    def exists(self, rel: str) -> bool:
        return (self.root / rel).exists()

    def dirs(self, rel: str) -> list[str]:
        d = self.root / rel
        return sorted(p.name for p in d.iterdir() if p.is_dir()) if d.exists() else []

    def files(self, rel: str) -> list[str]:
        d = self.root / rel
        return sorted(p.name for p in d.iterdir() if p.suffix.lower() in IMAGE_EXT) if d.exists() else []

    def read(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()


class GcsTree:
    """Read-only view of a dataset stored under gs://bucket/prefix (used on Cloud Run: licensed benchmark data
    is never baked into the container image)."""

    def __init__(self, uri: str):
        from google.cloud import storage as gcs

        bucket, _, prefix = uri.removeprefix("gs://").partition("/")
        self.bucket = gcs.Client().bucket(bucket)
        self.prefix = prefix.strip("/")
        self._names = {b.name for b in self.bucket.list_blobs(prefix=self.prefix + "/")}

    def _key(self, rel: str) -> str:
        return f"{self.prefix}/{rel}".rstrip("/")

    def exists(self, rel: str) -> bool:
        k = self._key(rel)
        return k in self._names or any(n.startswith(k + "/") for n in self._names)

    def dirs(self, rel: str) -> list[str]:
        k = self._key(rel) + "/"
        return sorted({n[len(k):].split("/")[0] for n in self._names if n.startswith(k) and "/" in n[len(k):]})

    def files(self, rel: str) -> list[str]:
        k = self._key(rel) + "/"
        return sorted(n[len(k):] for n in self._names
                      if n.startswith(k) and "/" not in n[len(k):] and Path(n).suffix.lower() in IMAGE_EXT)

    def read(self, rel: str) -> bytes:
        return self.bucket.blob(self._key(rel)).download_as_bytes()


def dataset_tree(data_root: Path, rel_path: str):
    """GCS when FOUNDRY_BENCHMARK_DATA_URI is set (Cloud Run), otherwise the local cache folder."""
    from ...config import get_settings

    uri = get_settings().benchmark_data_uri
    if uri:
        return GcsTree(uri.rstrip("/") + "/" + rel_path.removeprefix("_cache/"))
    return LocalTree(data_root / rel_path)


def import_vision(db: Database, storage: Storage, project: Project, vision: dict, data_root: Path, actor: str,
                  ctx: JobContext | None = None) -> dict:
    view = ImageView(project_id=project.id, name=vision["view"]["name"],
                     description=vision["view"].get("description", ""))
    db.put(view)
    ds = vision["dataset"]
    tree = dataset_tree(data_root, ds["path"])
    counts = {"normal": 0, "real_defect": 0}
    if ds.get("format") != "mvtec" or not tree.exists("train"):
        record_event(db, project.id, "benchmark.data_missing",
                     f"Benchmark image data not found at {ds['path']}; run scripts/fetch_benchmark_data.py. "
                     "Real-defect evaluation is unavailable until then.", actor=actor)
        return {"imported": 0, "missing": True}
    jobs = [(f"train/good/{f}", "normal", None, None) for f in tree.files("train/good")]
    for label in tree.dirs("test"):
        for f in tree.files(f"test/{label}"):
            if label == "good":
                jobs.append((f"test/good/{f}", "normal", "test", None))
            else:
                gt = f"ground_truth/{label}/{Path(f).stem}_mask.png"
                jobs.append((f"test/{label}/{f}", "real_defect", label, gt if tree.exists(gt) else None))
    for n, (rel, role, extra, gt) in enumerate(jobs):
        name = Path(rel).name
        if role == "normal":
            add_image(db, storage, project.id, view.id, name, tree.read(rel), "normal",
                      split="test" if extra == "test" else None, group_id=f"{rel.split('/')[0]}/{Path(rel).stem}",
                      origin="benchmark", read_only=True)
        else:
            add_image(db, storage, project.id, view.id, f"{extra}/{name}", tree.read(rel), "real_defect",
                      defect_label=extra, gt_mask=tree.read(gt) if gt else None, origin="benchmark", read_only=True)
        counts[role] += 1
        if ctx and n % 10 == 0:
            ctx.update(stage=f"Importing benchmark images {n + 1}/{len(jobs)}", progress=0.05 + 0.85 * n / len(jobs))
    splits = assign_splits(db, project.id, vision.get("val_fraction", 0.2), vision.get("split_seed", 0))

    fmeas = {r.record_id: r for r in db.list(FMEARecord, project_id=project.id) if r.record_id}
    approver = vision.get("approved_by", actor)
    for r in vision.get("regions", []):
        db.put(ImageRegion(project_id=project.id, view_id=view.id, name=r["name"],
                           polygon=[tuple(p) for p in r["polygon"]],
                           restrict_to_foreground=r.get("restrict_to_foreground", True),
                           fmea_record_ids=[fmeas[k].id for k in r.get("fmea_keys", []) if k in fmeas],
                           status="approved", approved_by=approver, approved_at=utcnow(),
                           note="Defined on normal training images only"))
    for label, key in vision.get("label_mapping", {}).items():
        if key in fmeas:
            db.put(DefectLabelMapping(project_id=project.id, defect_label=label, fmea_record_id=fmeas[key].id,
                                      approved_by=approver))
    record_event(db, project.id, "benchmark.imported",
                 f"Benchmark images imported from {ds.get('name', ds['path'])}: {counts['normal']} normal, "
                 f"{counts['real_defect']} real defect (held-out test); train/val split {splits}", actor=actor)
    return {"imported": sum(counts.values()), **counts, "splits": splits}


def image_counts(db: Database, project_id: str) -> dict:
    imgs = db.list(ImageAsset, project_id=project_id)
    out: dict[str, int] = {}
    for i in imgs:
        key = f"{i.role}:{i.split}"
        out[key] = out.get(key, 0) + 1
    return out
