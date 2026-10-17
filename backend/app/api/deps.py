"""Shared FastAPI dependencies."""

from __future__ import annotations

from fastapi import Header

from ..db import Database, get_db
from ..llm import GeminiClient, LLMError, get_llm
from ..storage import Storage, get_storage


def db_dep() -> Database:
    return get_db()


def storage_dep() -> Storage:
    return get_storage()


def llm_dep() -> GeminiClient | None:
    try:
        return get_llm()
    except LLMError:
        # Vertex explicitly requested but unavailable: surface as local mode; status endpoint reports why.
        return None


def actor_dep(x_user: str | None = Header(default=None)) -> str:
    """Display name for audit history. Identity should come from IAP/IAM in production."""
    name = (x_user or "engineer").strip()[:80]
    return name or "engineer"
