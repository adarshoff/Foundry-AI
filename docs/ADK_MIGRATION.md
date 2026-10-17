# Google ADK migration plan: multi-agent intelligence layer

## 0. Verified environment (2026-10-17)

* `google-adk==2.12.0` (latest), with `google-genai==2.31.0`.
* To remove a dependency conflict, `google-api-core` was pinned to `2.34.0`: ADK caps `opentelemetry-*` at
  1.42.1, while `google-api-core` 2.42 required ≥ 1.44. `pip check` now reports no broken requirements.
* Installing ADK resolved `fastapi` to 0.141.1 (from 0.143.2). All tests pass on 0.141.1.
* **API change verified against the installed package.** In ADK 2.x, `SequentialAgent`, `LoopAgent` and
  `ParallelAgent` emit `DeprecationWarning: ... deprecated in favor of Workflow`. Foundry therefore uses the
  graph-based `google.adk.workflow.Workflow`:
  * function nodes for deterministic steps;
  * `LlmAgent` nodes for Gemini reasoning;
  * routing maps for conditional branches;
  * conditional cycles with a state counter for bounded review loops (ADK rejects unconditional cycles).
  A probe ran this pattern with `DeprecationWarning` turned into an error, and it passed.
* Models: `LlmAgent(model=<Gemini on Vertex AI>)` in production. Tests inject a scripted `BaseLlm` subclass, so
  agents, tools and workflows are exercised offline. Live Gemini still needs billing on the GCP project.

## 1. Principle

Agents **propose and interpret**. Deterministic services **compute and decide**. An agent only acts through
custom ADK `FunctionTool`s, and every tool validates its input against stored project evidence:
* ids must exist;
* quotes must be found verbatim in the source records;
* fields must be schema fields;
* numbers must occur in the evidence.

Agents never compute metrics, risk scores, image processing or model training.

## 2. Where ADK replaces direct Gemini calls

| Current direct call (`llm.generate`) | Module | ADK agent (workflow) | Tools the agent uses | Deterministic part that stays |
|---|---|---|---|---|
| `header_mapping` | extraction.py | **schema_mapper** (W1 document understanding) | `list_unresolved_columns`, `propose_column_mapping` | parsing, multi-row headers, terminology rules, template memory, conflict detection, confidence gate, record building, review gate |
| `text_extraction` | extraction.py | schema_mapper, free-text branch (W1) | `get_page_text`, `submit_text_record` (quote-verified) | quote and score verification |
| `visual_assessment` | visual.py | **inspectability_assessor** (W1) | `list_failure_modes`, `record_inspectability` | keyword adapter (fallback), quote verification |
| `semantic_match` | matching.py | **relation_judge** (W1 coverage analysis) | `get_failure_mode`, `get_candidate_controls`, `record_relation` | candidate generation, citation verification, completeness checks, classification, RPN / priority |
| `explanation` | auditor.py | **finding_explainer** (W1) | `get_findings_to_explain`, `submit_explanation` (number grounding) | deterministic explanation (fallback) |
| `defect_spec` | vision/workflow.py | **defect_spec_agent** (W3) | `get_failure_mode`, `get_region`, `propose_spec` | variation bounds, approval gate |
| `sample_review` | vision/quality.py | **plausibility_reviewer** (W4) | `get_sample_images`, `submit_review` | Stage-A structural checks |
| *(none: deterministic today)* | vision/feedback.py | **performance_interpreter** (W5) | `get_feedback_metrics` (read-only numbers), `submit_interpretation` | all metrics and CIs |
| `corrective_action` | corrective.py | **corrective_action_agent** (W6) | `get_finding_evidence`, `submit_draft` (validated), `get_revalidation_report` | draft validation, revalidation diff |
| `llm_only_classification` | auditor.py | *stays a direct call* | none | it is an **evaluation baseline**; wrapping it in an agent would change what it measures |

## 3. Unchanged deterministic services

Parsing (PyMuPDF / openpyxl), rule mapping, record validation, candidate generation, completeness checks,
classification, risk scores, the knowledge graph, revalidation diffs, image processing, generation adapters,
the quality-gate Stage A, dataset leakage checks, model training, metrics, the 3D mapping and storage.

## 4. Workflow 1 (implemented first): document → evidence-linked findings

```
START → understand_documents ─┬─ "llm" ──→ schema_mapper (LlmAgent) ──→ apply_mappings
                              └─ "rules" ───────────────────────────────→ apply_mappings
apply_mappings ─┬─ "review" → human_mapping_gate   (terminal: waits for engineer approval)
                └─ "ok" ─────→ assess_inspectability (LlmAgent | keyword fn) → prepare_candidates
prepare_candidates → relation_judge (LlmAgent | local fn) → coverage_check
coverage_check ─┬─ "again" (unjudged failure modes, round < max_rounds) → relation_judge   (bounded loop)
                └─ "done" → finding_explainer (LlmAgent | deterministic fn) → persist_findings
```

* **Human gate.** A document whose column mapping needs review stops the workflow, with status
  `awaiting_review`. Nothing is audited from an unreviewed interpretation. After the engineer confirms the
  mapping (existing UI), the workflow is run again.
* **Fallback.** Without Gemini the same graph runs with deterministic nodes in the LLM positions, and every
  output records `local_rules` provenance. The two paths are never mixed silently.
* **Persistence.** Each run is an `AgentRun`, storing:
  * status and the node sequence;
  * every tool call: name, validated arguments, accepted or rejected, reason;
  * model and provider;
  * the referenced record ids (source evidence);
  * the resulting `AuditRun` id.
  The findings are ordinary `Finding`s: the graph, actions and revalidation work unchanged.

## 5. Agent evaluation

`services/agents/evaluation.py` scores each `AgentRun`:
* **Output quality,** against labelled reference sets: coverage-class accuracy, gap precision / recall, extraction
  field accuracy.
* **Grounding:** the share of agent claims whose quotes and ids were verified, and rejected tool calls.
* **Tool usage:**
  * every `record_relation` comes after `get_candidate_controls` for that failure mode;
  * no judgment for ids outside the candidate set;
  * every failure mode is judged within the loop bound;
  * the loop rounds are ≤ `max_rounds`;
  * no tool is called with an unknown id.

These metrics run in the automated tests with a scripted model, and against Gemini once billing is enabled.

## 6. Sequence

1. W1 + persistence + evaluation + tests (this step).
2. W3 defect spec and W4 plausibility review (both behind the existing human approval gates).
3. W5 performance interpretation and W6 corrective action / revalidation support.
4. Remove the migrated `llm.generate` call sites. `GeminiClient` remains only for the LLM-only baseline.

## 7. Status (2026-10-17)

| Item | Status | Evidence |
|---|---|---|
| W1 `document_to_findings` on `google.adk.workflow.Workflow` | Implemented | `services/agents/document_workflow.py`; runs with `DeprecationWarning` raised as an error |
| Agents: schema_mapper, inspectability_assessor, relation_judge, finding_explainer | Implemented | 9 tests in `tests/test_agents.py`, with a scripted `BaseLlm` |
| Human gate: unreviewed column mapping stops the workflow (`awaiting_review`) | Implemented, tested | `test_schema_mapping_agent_and_human_gate` |
| Bounded review loop (`MAX_JUDGE_ROUNDS = 3`) with a visible local fallback | Implemented, tested | `test_bounded_review_loop_falls_back_visibly` |
| Live-model failure → deterministic rerun with the recorded reason | Implemented, tested | `test_live_model_failure_falls_back_with_recorded_reason` |
| Persisted `AgentRun` (steps, tool calls with validation outcome, source refs, model calls, loop rounds) | Implemented | `GET /api/projects/{pid}/agent-runs/{id}` |
| Agent evaluation (quality vs reference labels, grounding, tool usage) | Implemented | `services/agents/evaluation.py`, `POST /api/agents/evaluate` |
| Upload path and sample loading no longer call Gemini directly | Done | uploads are deterministic; Gemini interpretation runs inside W1 |
| W3 to W6 (defect specification, plausibility review, performance interpretation, corrective action) | Implemented, tested; ran live in the cloud end-to-end check | `services/agents/vision_workflows.py`, `quality_workflows.py`, `tests/test_agents_vision.py` |
| Live Gemini behaviour of the agents | W1 measured against reference labels (README); W3 to W6 have no reference set yet | `POST /api/agents/evaluate` |

**Measured with the scripted stand-in** (`test_agent_workflow_with_scripted_gemini_is_grounded_and_recorded`).
These numbers show what the deterministic validation and classification do with *correct* relation judgements.
They are not Gemini quality.
* All 8 door-handle failure modes are classified as labelled, including DH-08, which the local rules adapter
  misjudges.
* Hallucinated candidate ids, skipped retrieval and an explanation with an invented torque value are all
  rejected and recorded.
* An invented evidence quote downgrades the inspectability verdict to `uncertain`.
