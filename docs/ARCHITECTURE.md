# Architecture

## Overview

```
 React + TypeScript (Vite, Tailwind, TanStack Query, React Flow, React Three Fiber, Recharts)
        │  JSON over /api  (X-User for audit attribution, optional X-API-Key)
        ▼
 FastAPI (Cloud Run) ── api/ ── services/workflow.py
        │                         │
        │      ┌──────────────────┼────────────────────────────────────┐
        │      ▼                  ▼                                    ▼
        │  parsing → extraction   auditor (validation + matching)      corrective / revalidation / graph / evaluation
        │                 │              │                                   │
        │                 └──── llm.py: Gemini on Vertex AI (google-genai, ADC) ┘
        ▼
 db.py (SQLite JSON store)      storage.py (local disk | private GCS bucket)
```

Each service module is pure Python and has no FastAPI imports, except `workflow.py`, which raises HTTP
errors. That keeps the intelligence layer unit-testable and reusable from the CLI scripts.

## Data model (`backend/app/schemas.py`)

| Entity | Key fields |
|---|---|
| `Project` | name, is_demo |
| `Document` | kind (`fmea`/`control_plan`), sha256, storage_uri, revision, revision_of, status, `ExtractionSummary` (method, provenance, column mapping, warnings) |
| `FMEARecord` | record_id, process_step, component_id, failure_mode, effect, cause, S/O/D, prevention/detection controls, recommended actions, `raw_values` (unparseable originals), `SourceRef`, corrected_fields |
| `ControlPlanRecord` | record_id, process_step, component_id, characteristic, control_method, acceptance_criteria, frequency, responsible_role, reaction_plan, linked_equipment, `SourceRef` |
| `SourceRef` | document_id/name, page, table_index, sheet, row, verbatim row text |
| `AuditRun` | documents, mode (`hybrid`/`keyword_baseline`/`llm_only`), `AuditConfig`, provenance, baseline_run_id, counts, duration, llm_calls |
| `Finding` | classification, `RiskProfile`, `ControlLink[]`, primary_control_id, `Issue[]`, explanation (+provenance), next_action, uncertainty, review status |
| `ControlLink` | relation, control_type, rationale, cited quotes, evidence_verified, judged_by (`Provenance`) |
| `CorrectiveAction` | ai_draft, current (edited), `DraftValidation`, status, history of `ReviewEvent` |
| `ComponentMapping` | component_id → mesh_name, status (`proposed`/`approved`), approved_by/at |
| `AuditEvent` | type, message, actor, timestamp |

Every engineering field is optional: missing information stays `None`. `Provenance` records whether a value
came from `gemini`, `local_rules`, `deterministic`, `keyword` or `engineer`, plus any `fallback_reason`.

## API contract (all under `/api`)

| Method & path | Purpose |
|---|---|
| `GET /health`, `GET /system/status` | liveness; AI provider, storage, limits |
| `GET/POST /projects`, `GET/DELETE /projects/{pid}` | projects |
| `GET /projects/{pid}/summary`, `GET /projects/{pid}/events` | dashboard figures, audit history |
| `POST /demo/load`, `POST /projects/{pid}/demo/revised-control-plan?revision_of=` | demo scenario through the real pipeline |
| `GET/POST /projects/{pid}/documents` (multipart `file`, `kind`, `revision_of`) | upload + extract |
| `GET /projects/{pid}/documents/{did}[/records|/file]` | metadata, extracted records, original file |
| `PATCH /projects/{pid}/records/{rid}` `{field, value}` | engineer correction |
| `POST/GET /projects/{pid}/audits`, `GET /projects/{pid}/audits/{rid}[/findings|/comparison]` | run and inspect audits |
| `GET /projects/{pid}/findings/{fid}`, `POST …/review` | finding detail with records; engineer review |
| `POST /projects/{pid}/revalidations` `{baseline_run_id, revised_control_plan_document_id}` | re-audit + comparison |
| `POST /projects/{pid}/findings/{fid}/actions`, `GET /projects/{pid}/actions` | draft / list corrective actions |
| `PATCH /projects/{pid}/actions/{aid}`, `POST …/decision` `{approve|reject|clarify, comment}` | edit, decide |
| `GET /projects/{pid}/graph?run_id&focus&depth` | NetworkX graph (or ego subgraph) |
| `GET/POST /projects/{pid}/model[/file]`, `GET /projects/{pid}/components`, `GET/PUT/DELETE …/component-mappings` | 3D asset and mappings |
| `POST /evaluation/run`, `GET /evaluation/latest` | measured evaluation |

The TypeScript mirror is `frontend/src/lib/types.ts`, and the typed client is `frontend/src/lib/api.ts`.
OpenAPI docs are served at `/docs`.

## Gemini integration (`backend/app/llm.py`)

- `google-genai` with `vertexai=True`, Application Default Credentials, and a configurable model
  (`FOUNDRY_GEMINI_MODEL`) and region.
- Every call uses `response_mime_type="application/json"` and a Pydantic `response_schema`. The response is
  re-validated with `model_validate_json` before use. Invalid output is retried, then raises `LLMError`.
- Retries use exponential backoff. Permanent errors (400/401/403/404) fail fast. There is a request timeout and a
  concurrency semaphore.
- **Prompt-injection defence:** uploaded text is always wrapped in `<untrusted_document_data>` tags, and the
  system instruction says it is data only. Outputs are constrained to schemas. Candidate IDs are opaque (`C1…Cn`)
  and mapped back server-side, so a hallucinated ID is ignored. Quotes must be found verbatim in the source.
  Numbers in explanations and drafts must exist in the evidence.
- Logs record the purpose, model, latency and error class. Prompts and responses are never logged.

| Purpose | Input | Output schema | Validation |
|---|---|---|---|
| `header_mapping` | unrecognised headers + 3 sample rows | header → field | header must exist, field must be in schema |
| `text_extraction` | page text (table-less PDFs) | records + `source_quote` | quote on page; scores present in quote |
| `semantic_match` | failure mode + ≤ 9 candidate controls | relation, type, rationale, quotes | IDs mapped; quotes verified, else downgraded |
| `explanation` | deterministic issues + records | 2–4 sentences | rejected if it introduces numbers |
| `corrective_action` | issues + records (`FMEA`, `CONTROL-n` refs) | structured draft | unsupported values / certification language flagged; refs mapped |
| `llm_only_classification` | failure mode + whole control plan | class + related IDs | baseline only |

## Risk matching and validation strategy

1. **FMEA validation:** missing failure mode, cause or step; missing or out-of-range scores; unparseable scores
   (kept in `raw_values`); no documented controls.
2. **Candidates:** `0.4·same step + 0.2·same component + 0.25·lexical Jaccard + 0.15·concept Jaccard`. The top-k
   candidates are kept, plus every control at the same process step.
3. **Relation judge:** Gemini, or the local thesaurus adapter / keyword baseline.
4. **Completeness checks** on each addressing control: required fields (configurable), vague acceptance (only
   when the text has no measurable value), vague reaction (only when it has no concrete containment verb),
   process-step and component mismatch.
5. **Governing control:** prefer the same step and component, then the most complete documentation.
6. **Classification:** a blocking issue gives *potentially inadequate*; a warning gives *requires review*; no
   related control gives *no matching control*; a partial relation gives *requires review*; invalid scores
   prevent *documented coverage*.
7. **Priority:** class weight × documented risk (RPN or severity), boosted for high-priority risk.

## Security

- Uploads: extension allow-list, magic-byte checks (PDF header, xlsx zip contents, GLB header), size limits,
  sanitised filenames, a storage-path traversal guard, and no PDF passwords.
- Credentials: none in the repository. ADC locally; the Cloud Run service account in production.
- Access: Cloud Run `--no-allow-unauthenticated` (IAM) and an optional `FOUNDRY_API_KEY` header. Documents are
  served only through the API with `Cache-Control: private, no-store`.
- The bucket is private, with uniform bucket-level access and public-access prevention. The service account
  has bucket-scoped object access only.
- Generic 500 handler: logs the exception class and path, never document content.
- No machine control: the system only reads documents and writes advisory records.

## Deployment

`Dockerfile` (multi-stage: Node builds the frontend, then a slim Python runtime as a non-root user) and
`deploy/cloudrun.sh`:

1. Enable the Run, Vertex AI, Storage, Cloud Build and Artifact Registry APIs.
2. Create the `foundry-run` service account with `roles/aiplatform.user`.
3. Create a private bucket and grant `roles/storage.objectUser` on that bucket only.
4. `gcloud builds submit`, then `gcloud run deploy` with environment variables, 2 GiB / 2 vCPU, a 300 s timeout,
   and `--max-instances 1` (see the SQLite limitation).
5. Grant `roles/run.invoker` to reviewers, or use `gcloud run services proxy`.

The health check is `GET /api/health`.
