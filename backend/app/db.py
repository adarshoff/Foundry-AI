"""Lightweight persistence: Pydantic documents stored as JSON in SQLite.

Each collection is a table ``(id, project_id, parent_id, created_at, data)``.
This keeps local development dependency-free while giving the service layer a
narrow repository interface that can be swapped for Firestore/Cloud SQL.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Iterable, TypeVar

from pydantic import BaseModel

from .schemas import (
    AgentRun, AuditEvent, AuditRun, ComponentMapping, ControlPlanRecord, CorrectiveAction, Document,
    DatasetVersion, DefectLabelMapping, DefectSpec, EvaluationRun, Finding, FMEARecord, GenerationBatch,
    ImageAsset, ImageRegion, ImageView, InspectionFeedback, InspectionModel, InspectionResult, Job, MappingMemory,
    ModelAsset, Project, SyntheticImage, VisualAssessment,
)

T = TypeVar("T", bound=BaseModel)

# collection name -> (model, attribute used as parent_id for filtering)
COLLECTIONS: dict[str, tuple[type[BaseModel], str | None]] = {
    "projects": (Project, None),
    "documents": (Document, None),
    "fmea_records": (FMEARecord, "document_id"),
    "control_records": (ControlPlanRecord, "document_id"),
    "audit_runs": (AuditRun, None),
    "findings": (Finding, "run_id"),
    "corrective_actions": (CorrectiveAction, "finding_id"),
    "component_mappings": (ComponentMapping, None),
    "model_assets": (ModelAsset, None),
    "events": (AuditEvent, None),
    "jobs": (Job, "subject_id"),
    "mapping_memory": (MappingMemory, None),
    "visual_assessments": (VisualAssessment, "document_id"),
    "image_views": (ImageView, None),
    "images": (ImageAsset, "view_id"),
    "image_regions": (ImageRegion, "view_id"),
    "defect_specs": (DefectSpec, "fmea_record_id"),
    "generation_batches": (GenerationBatch, None),
    "synthetic_images": (SyntheticImage, "batch_id"),
    "dataset_versions": (DatasetVersion, None),
    "inspection_models": (InspectionModel, "dataset_version_id"),
    "defect_label_mappings": (DefectLabelMapping, None),
    "evaluation_runs": (EvaluationRun, None),
    "inspection_results": (InspectionResult, "model_id"),
    "inspection_feedback": (InspectionFeedback, "evaluation_run_id"),
    "agent_runs": (AgentRun, None),
}
_MODEL_TO_COLLECTION = {model: name for name, (model, _) in COLLECTIONS.items()}


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        with self._lock:
            for name in COLLECTIONS:
                self._conn.execute(
                    f"CREATE TABLE IF NOT EXISTS {name} (id TEXT PRIMARY KEY, project_id TEXT, "
                    "parent_id TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, seq INTEGER, data TEXT NOT NULL)"
                )
                self._conn.execute(f"CREATE INDEX IF NOT EXISTS ix_{name}_project ON {name}(project_id)")
                self._conn.execute(f"CREATE INDEX IF NOT EXISTS ix_{name}_parent ON {name}(parent_id)")
            self._conn.commit()

    # -- helpers ------------------------------------------------------------
    @staticmethod
    def _collection(model: type[BaseModel]) -> str:
        return _MODEL_TO_COLLECTION[model]

    def put(self, obj: BaseModel) -> None:
        self.put_many([obj])

    def put_many(self, objs: Iterable[BaseModel]) -> None:
        with self._lock:
            for obj in objs:
                name = self._collection(type(obj))
                parent_attr = COLLECTIONS[name][1]
                project_id = getattr(obj, "project_id", None) if name != "projects" else obj.id  # type: ignore[attr-defined]
                parent_id = getattr(obj, parent_attr) if parent_attr else None
                existing = self._conn.execute(f"SELECT seq FROM {name} WHERE id=?", (obj.id,)).fetchone()  # type: ignore[attr-defined]
                if existing:
                    self._conn.execute(
                        f"UPDATE {name} SET data=?, project_id=?, parent_id=? WHERE id=?",
                        (obj.model_dump_json(), project_id, parent_id, obj.id),  # type: ignore[attr-defined]
                    )
                else:
                    seq = self._conn.execute(f"SELECT COALESCE(MAX(seq), 0) + 1 FROM {name}").fetchone()[0]
                    self._conn.execute(
                        f"INSERT INTO {name} (id, project_id, parent_id, seq, data) VALUES (?, ?, ?, ?, ?)",
                        (obj.id, project_id, parent_id, seq, obj.model_dump_json()),  # type: ignore[attr-defined]
                    )
            self._conn.commit()

    def get(self, model: type[T], obj_id: str) -> T | None:
        name = self._collection(model)
        with self._lock:
            row = self._conn.execute(f"SELECT data FROM {name} WHERE id=?", (obj_id,)).fetchone()
        return model.model_validate_json(row[0]) if row else None

    def list(self, model: type[T], project_id: str | None = None, parent_id: str | None = None) -> list[T]:
        """Return objects in insertion order, optionally filtered."""
        name = self._collection(model)
        sql, args = f"SELECT data FROM {name} WHERE 1=1", []
        if project_id is not None:
            sql += " AND project_id=?"
            args.append(project_id)
        if parent_id is not None:
            sql += " AND parent_id=?"
            args.append(parent_id)
        sql += " ORDER BY seq"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [model.model_validate_json(r[0]) for r in rows]

    def delete(self, model: type[BaseModel], obj_id: str) -> None:
        with self._lock:
            self._conn.execute(f"DELETE FROM {self._collection(model)} WHERE id=?", (obj_id,))
            self._conn.commit()

    def delete_where(self, model: type[BaseModel], project_id: str | None = None, parent_id: str | None = None) -> None:
        name = self._collection(model)
        sql, args = f"DELETE FROM {name} WHERE 1=1", []
        if project_id is not None:
            sql += " AND project_id=?"
            args.append(project_id)
        if parent_id is not None:
            sql += " AND parent_id=?"
            args.append(parent_id)
        with self._lock:
            self._conn.execute(sql, args)
            self._conn.commit()

    def delete_project(self, project_id: str) -> None:
        with self._lock:
            for name in COLLECTIONS:
                col = "id" if name == "projects" else "project_id"
                self._conn.execute(f"DELETE FROM {name} WHERE {col}=?", (project_id,))
            self._conn.commit()

    def close(self) -> None:
        self._conn.close()


_db: Database | None = None


def get_db() -> Database:
    global _db
    if _db is None:
        from .config import get_settings

        _db = Database(get_settings().db_path)
    return _db


def set_db(db: Database | None) -> None:
    """Used by tests to inject an isolated database."""
    global _db
    _db = db
