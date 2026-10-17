"""Object storage adapters: local filesystem (development) and Google Cloud Storage.

Uploaded documents are confidential engineering data: GCS buckets must be
private (uniform bucket-level access, no public principals). Files are served
only through the authenticated API, never via public URLs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from .config import Settings, get_settings


class Storage(Protocol):
    scheme: str

    def save(self, key: str, data: bytes, content_type: str) -> str: ...

    def load(self, uri: str) -> bytes: ...


class LocalStorage:
    scheme = "local"

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("Invalid storage key")
        return path

    def save(self, key: str, data: bytes, content_type: str) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return f"local://{key}"

    def load(self, uri: str) -> bytes:
        if not uri.startswith("local://"):
            raise ValueError(f"LocalStorage cannot read {uri.split(':')[0]} URIs")
        return self._path(uri.removeprefix("local://")).read_bytes()


class GCSStorage:
    scheme = "gs"

    def __init__(self, bucket: str):
        from google.cloud import storage  # imported lazily: optional in local dev

        self._client = storage.Client()
        self._bucket = self._client.bucket(bucket)
        self.bucket_name = bucket

    def save(self, key: str, data: bytes, content_type: str) -> str:
        blob = self._bucket.blob(key)
        blob.upload_from_string(data, content_type=content_type)
        return f"gs://{self.bucket_name}/{key}"

    def load(self, uri: str) -> bytes:
        prefix = f"gs://{self.bucket_name}/"
        if uri.startswith("local://"):
            # Demo assets bundled in the container image are stored locally.
            return LocalStorage(get_settings().local_storage_dir).load(uri)
        if not uri.startswith(prefix):
            raise ValueError("URI does not belong to the configured bucket")
        return self._bucket.blob(uri.removeprefix(prefix)).download_as_bytes()


_storage: Storage | None = None


def get_storage(settings: Settings | None = None) -> Storage:
    global _storage
    if _storage is None:
        settings = settings or get_settings()
        if settings.storage_backend == "gcs":
            if not settings.gcs_bucket:
                raise RuntimeError("FOUNDRY_GCS_BUCKET must be set when FOUNDRY_STORAGE_BACKEND=gcs")
            _storage = GCSStorage(settings.gcs_bucket)
        else:
            _storage = LocalStorage(settings.local_storage_dir)
    return _storage


def set_storage(storage: Storage | None) -> None:
    global _storage
    _storage = storage
