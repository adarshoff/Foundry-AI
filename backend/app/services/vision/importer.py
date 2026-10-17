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


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXT) if folder.exists() else []


def import_vision(db: Database, storage: Storage, project: Project, vision: dict, data_root: Path, actor: str,
                  ctx: JobContext | None = None) -> dict:
    view = ImageView(project_id=project.id, name=vision["view"]["name"],
                     description=vision["view"].get("description", ""))
    db.put(view)
    ds = vision["dataset"]
    root = (data_root / ds["path"]).resolve()
    counts = {"normal": 0, "real_defect": 0}
    if ds.get("format") != "mvtec" or not (root / "train").exists():
        record_event(db, project.id, "benchmark.data_missing",
                     f"Benchmark image data not found at {ds['path']}; run scripts/fetch_benchmark_data.py. "
                     "Real-defect evaluation is unavailable until then.", actor=actor)
        return {"imported": 0, "missing": True}
    jobs = [(p, "normal", None, None) for p in _files(root / "train" / "good")]
    for label_dir in sorted((root / "test").iterdir()):
        for p in _files(label_dir):
            if label_dir.name == "good":
                jobs.append((p, "normal", "test", None))
            else:
                gt = root / "ground_truth" / label_dir.name / f"{p.stem}_mask.png"
                jobs.append((p, "real_defect", label_dir.name, gt if gt.exists() else None))
    for n, (path, role, extra, gt) in enumerate(jobs):
        if role == "normal":
            add_image(db, storage, project.id, view.id, path.name, path.read_bytes(), "normal",
                      split="test" if extra == "test" else None, group_id=f"{path.parent.parent.name}/{path.stem}",
                      origin="benchmark", read_only=True)
        else:
            add_image(db, storage, project.id, view.id, f"{extra}/{path.name}", path.read_bytes(), "real_defect",
                      defect_label=extra, gt_mask=gt.read_bytes() if gt else None, origin="benchmark", read_only=True)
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
