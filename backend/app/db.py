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
    AgentRun, AgentToolCallChunk, AuditEvent, AuditRun, ComponentMapping, ControlPlanRecord, CorrectiveAction, Document,
    DatasetVersion, DefectLabelMapping, DefectSpec, EvaluationRun, Finding, FMEARecord, GenerationBatch,
    ImageAsset, ImageRegion, ImageView, InspectionFeedback, InspectionModel, InspectionResult, Job, MappingMemory,
    ModelAsset, Project, SyntheticImage, UsageCounter, VisualAssessment,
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
    "agent_tool_calls": (AgentToolCallChunk, "run_id"),
    "usage_counters": (UsageCounter, None),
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


class FirestoreDatabase:
    """Same repository interface as :class:`Database`, backed by Cloud Firestore (Native mode).

    Durable, multi-instance state for Cloud Run. Each record is a document ``{project_id, parent_id, seq, data}``
    with ``data`` holding the Pydantic JSON. Queries use only equality filters (served by Firestore's automatic
    single-field indexes, no composite indexes to deploy) and are ordered client-side by ``seq`` (insertion order,
    preserved on update).
    """

    MAX_DOC_BYTES = 1_000_000  # Firestore limit is 1 MiB per document

    def __init__(self, project: str | None = None, database: str = "(default)", prefix: str = ""):
        from google.cloud import firestore

        self._fs = firestore
        self.client = firestore.Client(project=project, database=database)
        self.prefix = prefix  # isolates test runs: collection names become f"{prefix}{name}"
        self._lock = threading.RLock()

    def _col(self, name: str):
        return self.client.collection(f"{self.prefix}{name}")

    @staticmethod
    def _collection(model: type[BaseModel]) -> str:
        return _MODEL_TO_COLLECTION[model]

    def put(self, obj: BaseModel) -> None:
        self.put_many([obj])

    _last_seq = 0
    _seq_lock = threading.Lock()

    @classmethod
    def _next_seq(cls) -> int:
        """Strictly increasing insertion sequence (time.time_ns() alone repeats within a batch on Windows)."""
        import time

        with cls._seq_lock:
            cls._last_seq = max(time.time_ns(), cls._last_seq + 1)
            return cls._last_seq

    def put_many(self, objs: Iterable[BaseModel]) -> None:
        objs = list(objs)
        for start in range(0, len(objs), 400):
            chunk = objs[start:start + 400]
            refs = [self._col(self._collection(type(o))).document(o.id) for o in chunk]  # type: ignore[attr-defined]
            existing = {snap.id: snap.get("seq") for snap in self.client.get_all(refs) if snap.exists}
            batch = self.client.batch()
            for obj, ref in zip(chunk, refs):
                name = self._collection(type(obj))
                parent_attr = COLLECTIONS[name][1]
                data = obj.model_dump_json()
                if len(data.encode()) > self.MAX_DOC_BYTES:
                    raise ValueError(f"{name}/{obj.id} exceeds the Firestore document size limit")  # type: ignore[attr-defined]
                batch.set(ref, {
                    "project_id": obj.id if name == "projects" else getattr(obj, "project_id", None),  # type: ignore[attr-defined]
                    "parent_id": getattr(obj, parent_attr) if parent_attr else None,
                    "seq": existing.get(ref.id) or self._next_seq(),
                    "data": data,
                })
            batch.commit()

    def get(self, model: type[T], obj_id: str) -> T | None:
        snap = self._col(self._collection(model)).document(obj_id).get()
        return model.model_validate_json(snap.get("data")) if snap.exists else None

    def list(self, model: type[T], project_id: str | None = None, parent_id: str | None = None) -> list[T]:
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self._col(self._collection(model))
        if project_id is not None:
            q = q.where(filter=FieldFilter("project_id", "==", project_id))
        if parent_id is not None:
            q = q.where(filter=FieldFilter("parent_id", "==", parent_id))
        snaps = sorted(q.stream(), key=lambda s: s.get("seq") or 0)
        return [model.model_validate_json(s.get("data")) for s in snaps]

    def delete(self, model: type[BaseModel], obj_id: str) -> None:
        self._col(self._collection(model)).document(obj_id).delete()

    def delete_where(self, model: type[BaseModel], project_id: str | None = None, parent_id: str | None = None) -> None:
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self._col(self._collection(model))
        if project_id is not None:
            q = q.where(filter=FieldFilter("project_id", "==", project_id))
        if parent_id is not None:
            q = q.where(filter=FieldFilter("parent_id", "==", parent_id))
        self._delete_query(q)

    def delete_project(self, project_id: str) -> None:
        from google.cloud.firestore_v1.base_query import FieldFilter

        for name in COLLECTIONS:
            self._delete_query(self._col(name).where(filter=FieldFilter("project_id", "==", project_id)))

    def _delete_query(self, q) -> None:
        batch, n = self.client.batch(), 0
        for snap in q.stream():
            batch.delete(snap.reference)
            n += 1
            if n % 400 == 0:
                batch.commit()
                batch = self.client.batch()
        if n % 400:
            batch.commit()

    def close(self) -> None:
        self.client.close()


_db: Database | FirestoreDatabase | None = None


def get_db() -> Database:
    global _db
    if _db is None:
        from .config import get_settings

        s = get_settings()
        if s.database_backend == "firestore":
            _db = FirestoreDatabase(project=s.gcp_project, database=s.firestore_database)  # type: ignore[assignment]
        else:
            _db = Database(s.db_path)
    return _db  # type: ignore[return-value]


def set_db(db: Database | None) -> None:
    """Used by tests to inject an isolated database."""
    global _db
    _db = db
