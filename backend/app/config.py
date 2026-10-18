"""Environment-based configuration for Foundry AI.

All settings can be overridden with environment variables prefixed ``FOUNDRY_``
(see ``.env.example``). No credentials are stored here: Google Cloud access uses
Application Default Credentials (ADC) locally and the Cloud Run service account
in production.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FOUNDRY_", env_file=".env", extra="ignore")

    # --- Runtime -----------------------------------------------------------
    environment: Literal["development", "production", "test"] = "development"
    data_dir: Path = REPO_DIR / "data" / "runtime"
    samples_dir: Path = REPO_DIR / "data" / "samples"  # sample projects: <id>/manifest.json
    benchmarks_dir: Path = REPO_DIR / "data" / "benchmarks"  # benchmark projects: <id>/manifest.json
    # gs://bucket/prefix holding benchmark image data (Cloud Run); empty = local data/benchmarks/_cache
    benchmark_data_uri: str | None = None
    # "thread" = in-process background workers; "inline" = run jobs synchronously (tests, scripts)
    job_mode: Literal["thread", "inline"] = "thread"
    job_workers: int = 2
    evaluation_dir: Path = REPO_DIR / "data" / "evaluation"  # contains reference/<set>/reference.json
    evaluation_results_dir: Path = REPO_DIR / "data" / "evaluation" / "results"
    frontend_dist: Path = REPO_DIR / "frontend" / "dist"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Optional shared API key. When set, every /api request must send X-API-Key.
    api_key: str | None = None

    # --- Public demo guard (see app/public.py) -----------------------------
    # When the service allows unauthenticated access, public_mode caps spend and protects shared data.
    public_mode: bool = False
    admin_key: str | None = None  # X-Admin-Key unlocks admin-only endpoints in public mode
    public_writes_per_minute: int = 30  # per client, any POST/PUT/PATCH/DELETE
    public_costly_per_hour: int = 12  # per client, requests that call Gemini or run heavy jobs
    public_costly_per_day: int = 150  # all clients together (persisted)
    public_paid_images_per_batch: int = 8
    public_paid_images_per_day: int = 40  # all clients together (persisted)

    # --- Uploads -----------------------------------------------------------
    max_upload_mb: int = 15
    max_model_upload_mb: int = 40

    # --- Persistence -------------------------------------------------------
    # sqlite = local file (development); firestore = Cloud Firestore Native (durable, multi-instance Cloud Run)
    database_backend: Literal["sqlite", "firestore"] = "sqlite"
    firestore_database: str = "(default)"

    # --- Storage -----------------------------------------------------------
    storage_backend: Literal["local", "gcs"] = "local"
    gcs_bucket: str | None = None

    # --- Generative AI -----------------------------------------------------
    # "vertex" = Gemini on Vertex AI, "local" = deterministic local adapter,
    # "auto" = vertex when a GCP project is configured, otherwise local.
    llm_provider: Literal["auto", "vertex", "local"] = "auto"
    gcp_project: str | None = None
    gcp_location: str = "us-central1"
    gemini_model: str = "gemini-2.5-flash"
    llm_timeout_s: float = 60.0
    llm_max_retries: int = 2
    llm_max_concurrency: int = 4
    agent_parallelism: int = 16  # parallel agent conversations (batches of failure modes) per workflow

    # --- Synthetic defect generation ----------------------------------------
    # "local" = procedural adapter; "gemini_image" = Gemini image model on Vertex AI (default Google adapter);
    # "imagen" = Imagen mask editing (deprecated API; only for projects with Imagen access)
    image_provider: Literal["local", "gemini_image", "imagen"] = "local"
    # Verified 2026-10-17: gemini-3.1-flash-image (served from the "global" endpoint) produced a plausible hairline
    # crack; gemini-2.5-flash-image produced a marker-like stroke. Imagen capability models were not available.
    gemini_image_model: str = "gemini-3.1-flash-image"
    gemini_image_location: str = "global"
    model_cache_dir: Path = REPO_DIR / "data" / "model_cache"  # pretrained backbone weights (downloaded once)
    imagen_model: str = "imagen-3.0-capability-001"
    image_timeout_s: float = 90.0
    max_image_upload_mb: int = 20

    @property
    def db_path(self) -> Path:
        return self.data_dir / "foundry.db"

    @property
    def local_storage_dir(self) -> Path:
        return self.data_dir / "storage"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
