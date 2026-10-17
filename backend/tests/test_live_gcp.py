"""Live Google Cloud integration (opt-in): FOUNDRY_LIVE_GCP=1 FOUNDRY_GCP_PROJECT=... FOUNDRY_GCS_BUCKET=...

Runs the real API against Cloud Firestore (isolated collection prefix) and Cloud Storage, then cleans up.
Skipped by default so the regular suite stays offline and free.
"""

from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient

LIVE = os.environ.get("FOUNDRY_LIVE_GCP") == "1"
pytestmark = pytest.mark.skipif(not LIVE, reason="set FOUNDRY_LIVE_GCP=1 to run live Google Cloud tests")


@pytest.fixture
def live_backends():
    from app.db import COLLECTIONS, FirestoreDatabase, set_db
    from app.storage import GCSStorage, set_storage

    prefix = f"test_{uuid.uuid4().hex[:8]}_"
    db = FirestoreDatabase(project=os.environ["FOUNDRY_GCP_PROJECT"], prefix=prefix)
    storage = GCSStorage(os.environ["FOUNDRY_GCS_BUCKET"])
    set_db(db)  # type: ignore[arg-type]
    set_storage(storage)
    yield db, storage
    for name in COLLECTIONS:  # remove every document written under the test prefix
        db._delete_query(db._col(name))


def test_firestore_repository_contract(live_backends):
    from app.schemas import AuditEvent, Project

    db, _ = live_backends
    p = Project(name="live")
    db.put(p)
    events = [AuditEvent(project_id=p.id, type="t", message=str(i)) for i in range(5)]
    db.put_many(events)
    events[0].message = "updated"
    db.put(events[0])  # update keeps insertion order
    got = db.list(AuditEvent, project_id=p.id)
    assert [e.message for e in got] == ["updated", "1", "2", "3", "4"]
    assert db.get(Project, p.id).name == "live"
    db.delete_project(p.id)
    assert db.get(Project, p.id) is None and db.list(AuditEvent, project_id=p.id) == []


def test_end_to_end_on_firestore_and_cloud_storage(live_backends):
    from app.main import app

    db, storage = live_backends
    client = TestClient(app)
    r = client.post("/api/samples/door_handle/load", headers={"X-User": "Live Test"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert all(d["status"] == "extracted" and d["storage_uri"].startswith("gs://") for d in docs)
    runs = client.get(f"/api/projects/{pid}/agent-runs").json()
    assert runs[0]["status"] == "completed"
    findings = client.get(f"/api/projects/{pid}/audits/{runs[0]['outputs']['audit_run_id']}/findings").json()
    assert len(findings) == 8
    original = client.get(f"/api/projects/{pid}/documents/{docs[0]['id']}/file")
    assert original.status_code == 200 and len(original.content) > 1000  # streamed back from the private bucket
    client.delete(f"/api/projects/{pid}")
    from google.cloud import storage as gcs

    for blob in gcs.Client().bucket(os.environ["FOUNDRY_GCS_BUCKET"]).list_blobs(prefix=f"projects/{pid}/"):
        blob.delete()
