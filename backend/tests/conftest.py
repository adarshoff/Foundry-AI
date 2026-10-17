from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("FOUNDRY_ENVIRONMENT", "test")
os.environ["FOUNDRY_LLM_PROVIDER"] = "local"

from app import llm as llm_module  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import Database, set_db  # noqa: E402
from app.jobs import JobRunner, set_runner  # noqa: E402
from app.services.agents.runtime import reset_agent_model, set_agent_model  # noqa: E402
from app.schemas import ControlPlanRecord, FMEARecord, SourceRef  # noqa: E402
from app.storage import LocalStorage, set_storage  # noqa: E402

REPO = BACKEND.parent
SAMPLES = REPO / "data" / "samples"
DEMO = SAMPLES / "brake_corner_module"
DOOR = SAMPLES / "door_handle"
REFERENCE = REPO / "data" / "evaluation" / "reference"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Fresh database, storage and local-mode LLM for every test."""
    settings = get_settings()
    monkeypatch.setattr(settings, "api_key", None)
    monkeypatch.setattr(settings, "evaluation_results_dir", tmp_path / "evaluation_results")
    db = Database(tmp_path / "test.db")
    set_db(db)
    set_storage(LocalStorage(tmp_path / "storage"))
    llm_module.set_llm(None)
    set_runner(JobRunner("inline"))  # jobs complete before the request returns: deterministic tests
    set_agent_model(None)  # ADK workflows run with deterministic nodes unless a test injects a scripted model
    yield db
    db.close()
    set_db(None)
    set_storage(None)
    llm_module.reset_llm()
    set_runner(None)
    reset_agent_model()


# ---------------------------------------------------------------------------
# Record factories
# ---------------------------------------------------------------------------


def src(doc: str = "doc_x", row: int = 1) -> SourceRef:
    return SourceRef(document_id=doc, document_name=f"{doc}.xlsx", sheet="S", row=row, text="row text")


def fm(**kw) -> FMEARecord:
    base = dict(project_id="p", document_id="doc_f", record_id="FM-1", process_step="OP30 Bolting",
                component_id="BLT-1", failure_mode="Incorrect bolt torque", potential_cause="Tool drift",
                failure_effect="Loosening", severity=8, occurrence=3, detection=4,
                prevention_controls="Tool PM", detection_controls="Torque monitoring", source=src("doc_f"))
    base.update(kw)
    return FMEARecord(**base)


def cp(**kw) -> ControlPlanRecord:
    base = dict(project_id="p", document_id="doc_c", record_id="CP-1", process_step="OP30 Bolting",
                component_id="BLT-1", characteristic="Bolt torque", control_method="Torque monitoring by nutrunner",
                acceptance_criteria="40-50 N·m", frequency="100%", responsible_role="Operator",
                reaction_plan="Stop, quarantine parts, re-torque", source=src("doc_c"))
    base.update(kw)
    return ControlPlanRecord(**base)


class FakeGemini:
    """Scripted stand-in for GeminiClient used to test Gemini code paths without network calls.

    ``responses`` maps a purpose (e.g. "semantic_match") to a callable(prompt) -> pydantic object
    or an Exception instance to raise.
    """

    provider = "gemini"
    model = "fake-gemini"

    def __init__(self, responses: dict):
        self.responses = responses
        self.calls = 0
        self.prompts: list[tuple[str, str]] = []

        class _S:
            llm_max_concurrency = 1

        self.settings = _S()

    def provenance(self):
        from app.schemas import Provenance

        return Provenance(provider="gemini", model=self.model)

    def generate(self, *, purpose, prompt, schema, system=None, temperature=0.0):
        self.calls += 1
        self.prompts.append((purpose, prompt))
        handler = self.responses.get(purpose)
        if handler is None:
            from app.llm import LLMError

            raise LLMError(f"no scripted response for {purpose}")
        if isinstance(handler, Exception):
            raise handler
        result = handler(prompt)
        return schema.model_validate(result if isinstance(result, dict) else result.model_dump())
