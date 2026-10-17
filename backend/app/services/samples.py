"""Registry of sample and benchmark projects.

A sample or benchmark is a folder with a ``manifest.json``. Loading one creates an ordinary project and pushes
every file through the same public pipeline as an engineer's upload (validation, storage, extraction jobs,
mappings). Nothing in the platform code refers to a particular sample, product or dataset.

Manifest format::

    {
      "id": "door_handle", "name": "...", "description": "...", "data_status": "...",
      "documents": [{"file": "PFMEA.xlsx", "kind": "fmea"},
                    {"file": "CP_RevA.pdf", "kind": "control_plan"},
                    {"file": "CP_RevB.pdf", "kind": "control_plan", "revision": true}],
      "model": {"file": "part.glb", "component_mapping": "component_mapping.json"},   # optional
      "auto_audit": true
    }

Documents flagged ``revision`` are not loaded up front; they can be uploaded later as a revision of the
first document of the same kind (``upload_revision``) to demonstrate revalidation.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from fastapi import HTTPException

from ..config import get_settings
from ..db import Database
from ..jobs import get_runner, wait_for
from ..llm import GeminiClient
from ..schemas import ComponentMapping, Document, DocumentKind, Job, ModelAsset, Project, utcnow
from ..security import DOCUMENT_TYPES, validate_upload
from ..storage import Storage
from .workflow import ingest_document, record_event, require_project

RegistryKind = Literal["sample", "benchmark"]


def _root(kind: RegistryKind) -> Path:
    s = get_settings()
    return s.samples_dir if kind == "sample" else s.benchmarks_dir


def list_registry(kind: RegistryKind) -> list[dict]:
    root = _root(kind)
    out = []
    for path in sorted(root.glob("*/manifest.json")) if root.exists() else []:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest.setdefault("id", path.parent.name)
        out.append({k: manifest.get(k) for k in ("id", "name", "description", "data_status", "product")}
                   | {"kind": kind, "documents": len(manifest.get("documents", []))})
    return out


def get_manifest(kind: RegistryKind, entry_id: str) -> tuple[dict, Path]:
    folder = (_root(kind) / entry_id).resolve()
    if _root(kind).resolve() not in folder.parents or not (folder / "manifest.json").exists():
        raise HTTPException(404, f"Unknown {kind} '{entry_id}'")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    manifest.setdefault("id", entry_id)
    return manifest, folder


def _read(folder: Path, name: str) -> bytes:
    path = (folder / name).resolve()
    if folder not in path.parents or not path.exists():
        raise HTTPException(500, f"Registry file missing: {name}")
    return path.read_bytes()


def load_entry(db: Database, storage: Storage, llm: GeminiClient | None, kind: RegistryKind, entry_id: str,
               actor: str) -> Project:
    manifest, folder = get_manifest(kind, entry_id)
    project = Project(name=manifest["name"], description=manifest.get("description", ""), kind=kind,
                      source_id=manifest["id"], is_demo=True)
    db.put(project)
    record_event(db, project.id, "project.created",
                 f"{kind.title()} project created from registry '{manifest['id']}'"
                 + (f" ({manifest['data_status']})" if manifest.get("data_status") else ""), actor=actor)
    limit = get_settings().max_upload_mb
    loaded: dict[str, Document] = {}
    for entry in manifest.get("documents", []):
        if entry.get("revision"):
            continue
        upload = validate_upload(entry["file"], _read(folder, entry["file"]), allowed=DOCUMENT_TYPES, max_mb=limit)
        doc = ingest_document(db, storage, llm, project.id, DocumentKind(entry["kind"]), upload, actor=actor)
        loaded.setdefault(entry["kind"], doc)
    model = manifest.get("model")
    if model:
        glb = _read(folder, model["file"])
        uri = storage.save(f"projects/{project.id}/models/{model['file']}", glb, "model/gltf-binary")
        db.put(ModelAsset(project_id=project.id, filename=model["file"], storage_uri=uri, size_bytes=len(glb),
                          sha256=hashlib.sha256(glb).hexdigest()))
        if model.get("component_mapping"):
            mapping = json.loads(_read(folder, model["component_mapping"]))
            for m in mapping["mappings"]:
                db.put(ComponentMapping(project_id=project.id, component_id=m["component_id"],
                                        mesh_name=m["mesh_name"], label=m.get("label", ""), status="approved",
                                        approved_by=mapping.get("approved_by", "registry configuration"),
                                        approved_at=utcnow()))
            record_event(db, project.id, "components.mapped",
                         f"{len(mapping['mappings'])} component mappings loaded from the {kind} configuration",
                         actor=actor)
    if manifest.get("auto_audit", True):
        wait_for(db, [d.job_id for d in loaded.values() if d.job_id])
        fmea, cp = (db.get(Document, loaded[k].id) if k in loaded else None for k in ("fmea", "control_plan"))
        if fmea and cp and fmea.status in ("extracted", "mapping_review") and cp.status in ("extracted",
                                                                                              "mapping_review"):
            from .agents.document_workflow import run_document_to_findings

            run_document_to_findings(db, storage, project.id, fmea.id, cp.id, actor=actor)
    if manifest.get("vision"):
        from .vision.importer import import_vision

        wait_for(db, [d.job_id for d in loaded.values() if d.job_id])  # failure-mode ids must exist first
        job = Job(project_id=project.id, type="benchmark.import", subject_id=project.id, created_by=actor,
                  stage="Queued")
        get_runner().submit(db, job, lambda ctx: import_vision(db, storage, project, manifest["vision"],
                                                               _root(kind), actor, ctx))
    return project


def upload_revision(db: Database, storage: Storage, llm: GeminiClient | None, project_id: str, revision_of: str,
                    actor: str) -> Document:
    """Upload the registry's revised document for a sample/benchmark project as a new revision."""
    project = require_project(db, project_id)
    if project.kind == "user" or not project.source_id:
        raise HTTPException(400, "Only sample and benchmark projects bundle revised documents")
    previous = db.get(Document, revision_of)
    if previous is None or previous.project_id != project_id:
        raise HTTPException(404, "Document not found")
    manifest, folder = get_manifest(project.kind, project.source_id)  # type: ignore[arg-type]
    entry = next((e for e in manifest.get("documents", []) if e.get("revision") and e["kind"] == previous.kind.value),
                 None)
    if entry is None:
        raise HTTPException(404, "This project has no bundled revision for that document kind")
    upload = validate_upload(entry["file"], _read(folder, entry["file"]), allowed=DOCUMENT_TYPES,
                             max_mb=get_settings().max_upload_mb)
    return ingest_document(db, storage, llm, project_id, previous.kind, upload, revision_of=revision_of, actor=actor)
