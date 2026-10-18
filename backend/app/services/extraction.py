"""Structured extraction of FMEA and Control Plan records from arbitrary table layouts.

Every source column receives an explicit, reviewable interpretation (:class:`ColumnMapping`):

1. ``engineer``        an engineer confirmed or edited the mapping for this document (re-extraction).
2. ``template_memory`` an engineer confirmed this header text earlier in the same project.
3. ``rules``           deterministic vocabulary covering AIAG-4 and AIAG-VDA terminology.
4. ``gemini``          Gemini proposes a field and a confidence for the remaining headers, from the header
                       text and sample rows (wrapped as untrusted data, restricted to real headers/fields).

Only ``accepted`` and ``confirmed`` columns are extracted. A column is ``needs_review`` when nothing could
interpret it, Gemini was not confident, or two columns claim the same field. The document then waits for
engineer review, while the records from confident columns are still available, so nothing is hidden.

For PDFs without detectable tables, Gemini extracts records from page text; every record must carry a
verbatim quote verified against the page, and every numeric score must appear in that quote.

Missing information stays ``None``.
"""

from __future__ import annotations

import re
import time

from pydantic import BaseModel, Field

from ..llm import GeminiClient, LLMError, untrusted
from ..schemas import (
    CONTROL_PLAN_FIELDS, FMEA_FIELDS, SCORE_FIELDS, ColumnMapping, ControlPlanRecord, Document, DocumentKind,
    ExtractionSummary, FMEARecord, Provenance, SourceRef,
)
from .parsing import GROUP_SEP, ParsedDocument, RawTable, parse_document
from .text import clean, norm

IGNORE = "__ignore__"  # recognised column that is intentionally not extracted (e.g. RPN)
GEMINI_ACCEPT_CONFIDENCE = 0.8
RULE_CONFIDENCE = 0.95
MEMORY_CONFIDENCE = 0.99

FMEA_HEADER_RULES: list[tuple[str, str]] = [
    (IGNORE, r"special ?char"),
    ("defect_type", r"defect (type|category|class)|type of defect"),
    ("defect_location", r"(defect|failure) (location|zone|area|position)|^location$|^zone$"),
    ("recommended_actions", r"recommend|optimi[sz]ation|(prevention|detection) action|actions? planned"),
    ("prevention_controls", r"prevent"),
    ("detection_controls", r"(control|method).*detect|detect.*(control|method)|current.*detect"),
    ("failure_effect", r"effect"),
    ("potential_cause", r"cause|mechanism"),
    (IGNORE, r"^rpn$|risk priority|action priority|^ap$|responsib|target date|action taken|class(ification)?$|"
             r"special char|^remarks?$|^comments?$|^status$"),
    ("severity", r"^(sev|severity|s)\.?$|^severity"),
    ("occurrence", r"^(occ|occurrence|o)\.?$|^occurr"),
    ("detection", r"^(det|detection|d|detectability)\.?$"),
    ("failure_mode", r"failure mode|potential failure|^failure$|^mode$"),
    ("record_id", r"^(fmea|fm|pfmea)?\s*(id|item|no|nr|ref|#|number|line)\.?$|^item( no\.?)?$"),
    ("product_id", r"^product( (id|no|nr|number|code))?$|^part (family|program)|process item"),
    (IGNORE, r"work element|function of"),  # AIAG-VDA structure/function columns that are not schema fields
    ("component_id", r"component|part (no|number|id)|^part$|item code"),
    ("process_step", r"process|operation|^op\b|step|function"),
]

CP_HEADER_RULES: list[tuple[str, str]] = [
    (IGNORE, r"special ?char|^class$|^sc$|^cc$"),  # first: "special" would otherwise match "spec"
    ("reaction_plan", r"reaction|countermeasure|containment|non.?conform"),
    ("inspection_type", r"inspection type|control type|type of (control|inspection)|^type$|"
                        r"evaluation.*technique|measurement technique"),
    ("acceptance_criteria", r"\bspec|tolerance|acceptance|criteria|limit"),
    ("frequency", r"freq|sample|interval|sampling"),
    ("responsible_role", r"responsib|owner|role|who"),
    ("linked_equipment", r"equipment|machine|device|jig|tool"),
    ("control_method", r"control method|method|technique|evaluation|measurement|inspection"),
    ("characteristic", r"characteristic|feature|parameter|^product$|^process characteristic"),
    (IGNORE, r"^remarks?$|^comments?$"),
    ("record_id", r"^(cp|control plan|char\.?)?\s*(id|item|no|nr|ref|#|number|line)\.?$"),
    ("component_id", r"component|part (no|number|id)|^part$"),
    ("process_step", r"process|operation|^op\b|step"),
]

# AIAG-VDA (2019) abbreviations written in parentheses, e.g. "Failure Mode (FM)", "Detection (D)".
VDA_ABBREVIATIONS: dict[DocumentKind, dict[str, str]] = {
    DocumentKind.fmea: {
        "fm": "failure_mode", "fe": "failure_effect", "fc": "potential_cause", "pc": "prevention_controls",
        "dc": "detection_controls", "s": "severity", "o": "occurrence", "d": "detection", "ap": IGNORE,
        "rpn": IGNORE,
    },
    DocumentKind.control_plan: {},
}

CORE_FIELDS = {DocumentKind.fmea: {"failure_mode"}, DocumentKind.control_plan: {"characteristic", "control_method"}}
# Fields where several source columns may legitimately be concatenated (e.g. two detection-control columns).
# AIAG control plans split the characteristic (product / process), the frequency (sample size / frequency) and
# the step (number / name) across several columns.
JOINABLE_FIELDS = {"prevention_controls", "detection_controls", "recommended_actions", "characteristic",
                   "frequency", "process_step"}


def _rules(kind: DocumentKind) -> list[tuple[str, str]]:
    return FMEA_HEADER_RULES if kind == DocumentKind.fmea else CP_HEADER_RULES


def schema_fields(kind: DocumentKind) -> list[str]:
    return FMEA_FIELDS if kind == DocumentKind.fmea else CONTROL_PLAN_FIELDS


def _clean_header(text: str) -> str:
    h = norm(text).replace("(s)", "").replace("/", " ").strip(" :")
    return re.sub(r"\s+", " ", h)


def _match_rules(h: str, kind: DocumentKind) -> str | None:
    if not h:
        return None
    abbr = re.search(r"\(([a-z]{1,3})\)\s*$", h)
    if abbr and abbr.group(1) in VDA_ABBREVIATIONS[kind]:
        return VDA_ABBREVIATIONS[kind][abbr.group(1)]
    # PDF cells may split words across lines ("Compon ent"); trailing "(..)" qualifiers are optional.
    candidates = [c for c in (h, h.replace(" ", ""), re.sub(r"\s*\([^)]*\)\s*$", "", h)) if c]
    for field, pattern in _rules(kind):  # rule priority first, then spelling variant
        if any(re.search(pattern, c) for c in candidates):
            return field
    return None


def map_header(header: str | None, kind: DocumentKind) -> str | None:
    """Rule-based interpretation of a header.

    Grouped headers ("Group › Sub") need the group for context ("Characteristics › Process" is a process
    characteristic, "Current Controls › Detection" a detection control), except for identifier columns
    ("Characteristics › No."), which are unambiguous on their own.
    """
    if not header:
        return None
    if GROUP_SEP not in header:
        return _match_rules(_clean_header(header), kind)
    sub = _match_rules(_clean_header(header.split(GROUP_SEP)[-1]), kind)
    if sub == "record_id":
        return sub
    return _match_rules(_clean_header(header), kind) or sub


def header_scorer(kind: DocumentKind):
    """Number of distinct schema fields a candidate header row identifies (duplicates count once)."""
    def score(cells: list[str | None]) -> int:
        fields = {map_header(c, kind) for c in cells if c and len(c) < 120}
        return len(fields - {None, IGNORE})
    score.cache_key = f"header:{kind.value}"  # type: ignore[attr-defined]  # parse cache key (same scorer = same parse)
    return score


# ---------------------------------------------------------------------------
# Gemini assisted pieces
# ---------------------------------------------------------------------------


class _HeaderMapping(BaseModel):
    header: str
    field: str | None
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class _HeaderMappingResult(BaseModel):
    mappings: list[_HeaderMapping]


HEADER_SYSTEM = """You interpret column headers of manufacturing quality tables (Process FMEA / Control Plan)
whose terminology varies between companies, templates and languages.
- Map each listed header to exactly one allowed field, or null when the column holds no schema field
  (RPN, dates, signatures, revision marks, free remarks).
- confidence: your probability (0-1) that the mapping is correct. Use < 0.8 whenever the header or the sample
  values are ambiguous; an engineer reviews those.
- Use the header text exactly as given."""


def gemini_map_headers(llm: GeminiClient, table: RawTable, unmapped: list[str], kind: DocumentKind,
                       already: dict[str, str]) -> dict[str, tuple[str | None, float, str]]:
    samples = "\n".join(" | ".join(c or "" for c in r.cells) for r in table.rows[:4])
    doc_label = "Process FMEA" if kind == DocumentKind.fmea else "Control Plan"
    prompt = (
        f"A {doc_label} table has these column headers that rule-based parsing could not interpret:\n"
        f"{unmapped}\n\nColumns already identified: {already}\n\n"
        f"Allowed target fields: {schema_fields(kind)}\n\n"
        "Header row and first rows of the table:\n"
        + untrusted("table", " | ".join(h or "" for h in table.header) + "\n" + samples)
    )
    result = llm.generate(purpose="header_mapping", prompt=prompt, schema=_HeaderMappingResult, system=HEADER_SYSTEM)
    valid_fields = set(schema_fields(kind))
    out: dict[str, tuple[str | None, float, str]] = {}
    for m in result.mappings:
        if m.header not in unmapped or m.header in out:
            continue  # ignore invented or duplicate headers
        field = m.field if m.field in valid_fields else None
        out[m.header] = (field, float(m.confidence), m.reason[:300])
    return out


class _TextRecord(BaseModel):
    record_id: str | None = None
    product_id: str | None = None
    process_step: str | None = None
    component_id: str | None = None
    failure_mode: str | None = None
    failure_effect: str | None = None
    potential_cause: str | None = None
    severity: str | None = None
    occurrence: str | None = None
    detection: str | None = None
    prevention_controls: str | None = None
    detection_controls: str | None = None
    recommended_actions: str | None = None
    defect_type: str | None = None
    defect_location: str | None = None
    characteristic: str | None = None
    control_method: str | None = None
    inspection_type: str | None = None
    acceptance_criteria: str | None = None
    frequency: str | None = None
    responsible_role: str | None = None
    reaction_plan: str | None = None
    linked_equipment: str | None = None
    source_quote: str


class _TextExtractionResult(BaseModel):
    records: list[_TextRecord]


def gemini_extract_text(llm: GeminiClient, parsed: ParsedDocument, kind: DocumentKind) -> tuple[list[dict], list[str]]:
    """Extract records from free-text PDF pages. Returns dicts with fields + page + quote."""
    fields = schema_fields(kind)
    out: list[dict] = []
    warnings: list[str] = []
    for page, text in parsed.page_texts:
        if not text.strip():
            continue
        prompt = (
            f"Extract every {'FMEA failure-mode' if kind == DocumentKind.fmea else 'control plan'} record "
            f"from this page. Only populate these fields: {fields}. Leave a field null when the page does not "
            "state it. For each record give source_quote: a short verbatim span (max 200 characters) copied "
            "exactly from the page that contains the record's main statement and its scores if any.\n\n"
            + untrusted(f"page {page}", text[:20000])
        )
        result = llm.generate(purpose="text_extraction", prompt=prompt, schema=_TextExtractionResult)
        for rec in result.records:
            if not rec.source_quote or norm(rec.source_quote) not in norm(text):
                warnings.append(f"Page {page}: discarded a Gemini record whose quote was not found on the page")
                continue
            values = {f: getattr(rec, f) for f in fields}
            for score in SCORE_FIELDS:
                if values.get(score) and not re.search(rf"\b{re.escape(str(values[score]))}\b", rec.source_quote):
                    warnings.append(f"Page {page}: {score} '{values[score]}' not present in cited text; left empty")
                    values[score] = None
            out.append({**values, "_page": page, "_quote": rec.source_quote})
    return out, warnings


# ---------------------------------------------------------------------------
# Schema mapping proposal
# ---------------------------------------------------------------------------


def _column_samples(table: RawTable, col: int, n: int = 3) -> list[str]:
    out = []
    for row in table.rows:
        v = row.cells[col] if col < len(row.cells) else None
        if v:
            out.append(v[:120])
            if len(out) >= n:
                break
    return out


AgentProposals = dict[tuple[str, int], tuple[str | None, float, str]]  # (table, column) -> (field, confidence, reason)


def _apply_proposal(c: ColumnMapping, field: str | None, conf: float, reason: str, source: str) -> None:
    """Confidence gate shared by the ADK agent and the direct Gemini path: below the threshold, the proposal is
    kept for the reviewer but not applied."""
    c.method, c.confidence, c.field = "gemini", round(conf, 2), field
    if field is None and conf >= GEMINI_ACCEPT_CONFIDENCE:
        c.status, c.reason = "ignored", f"{source}: not a schema field. {reason}"
    elif field is not None and conf >= GEMINI_ACCEPT_CONFIDENCE:
        c.status, c.reason = "accepted", f"{source}: {reason}"
    else:
        c.reason = f"{source} was not confident ({conf:.2f}). {reason}"


def propose_mapping(kind: DocumentKind, table: RawTable, llm: GeminiClient | None,
                    memory: dict[str, str | None] | None = None,
                    overrides: dict[int, ColumnMapping] | None = None,
                    agent_proposals: AgentProposals | None = None) -> tuple[list[ColumnMapping], str | None]:
    """Interpret every column of ``table``. Returns (mappings, Gemini fallback reason).

    ``agent_proposals`` (from the ADK schema_mapper agent) take the place of the direct Gemini call."""
    memory = memory or {}
    overrides = overrides or {}
    cols: list[ColumnMapping] = []
    for i, header in enumerate(table.header):
        h = header or ""
        samples = _column_samples(table, i)
        base = dict(table=table.key, column=i, header=h, samples=samples)
        if i in overrides:
            o = overrides[i]
            cols.append(ColumnMapping(**base, field=o.field, method="engineer", confidence=1.0,
                                      status="confirmed" if o.field else "ignored",
                                      reason=o.reason or "Confirmed by engineer"))
            continue
        if h and norm(h) in memory:
            field = memory[norm(h)]
            cols.append(ColumnMapping(**base, field=field, method="template_memory", confidence=MEMORY_CONFIDENCE,
                                      status="accepted" if field else "ignored",
                                      reason="Header confirmed by an engineer earlier in this project"))
            continue
        rule = map_header(h, kind)
        if rule == IGNORE:
            cols.append(ColumnMapping(**base, method="rules", confidence=RULE_CONFIDENCE, status="ignored",
                                      reason="Recognised column that is not extracted (e.g. RPN, dates, remarks)"))
        elif rule:
            cols.append(ColumnMapping(**base, field=rule, method="rules", confidence=RULE_CONFIDENCE,
                                      status="accepted", reason="Standard FMEA / control-plan terminology"))
        elif not samples:
            cols.append(ColumnMapping(**base, status="ignored", reason="Column is empty"))
        else:
            cols.append(ColumnMapping(**base, status="needs_review",
                                      reason="Header not recognised by the terminology rules"))

    fallback: str | None = None
    pending = [c for c in cols if c.status == "needs_review" and c.header]
    if pending and agent_proposals is not None:
        # Proposals recorded by the ADK schema_mapper agent through its validated tool (see services/agents).
        for c in pending:
            prop = agent_proposals.get((table.key, c.column))
            if prop is None:
                c.reason += "; the schema-mapping agent made no proposal"
                continue
            _apply_proposal(c, *prop, source="Gemini agent")
    elif pending and llm is not None:
        try:
            proposals = gemini_map_headers(llm, table, [c.header for c in pending], kind,
                                           {c.header: c.field for c in cols if c.field})
            for c in pending:
                if c.header not in proposals:
                    c.reason = "Gemini did not propose a mapping for this header"
                    continue
                _apply_proposal(c, *proposals[c.header], source="Gemini")
        except LLMError as exc:
            fallback = str(exc)
            for c in pending:
                c.reason += "; Gemini mapping failed"
    elif pending:
        for c in pending:
            c.reason += "; Gemini not configured, engineer mapping required"

    # Conflicts: two applied columns claiming a non-joinable field. The first keeps it; the others need review.
    claimed: dict[str, ColumnMapping] = {}
    for c in cols:
        if c.status not in ("accepted", "confirmed") or not c.field:
            continue
        first = claimed.get(c.field)
        if first is None:
            claimed[c.field] = c
        elif c.field not in JOINABLE_FIELDS and c.status != "confirmed":
            c.status = "needs_review"
            c.reason = f"Column '{first.header}' is already mapped to {c.field}; confirm which column applies"
    return cols, fallback


# ---------------------------------------------------------------------------
# Record construction
# ---------------------------------------------------------------------------


def _parse_score(value: str | None) -> tuple[int | None, str | None]:
    if value is None:
        return None, None
    m = re.fullmatch(r"\s*(\d{1,3})(?:\.0+)?\s*", value)
    if m:
        return int(m.group(1)), None
    return None, value  # unparseable: preserve original for validation


def _build_record(kind: DocumentKind, values: dict[str, str | None], doc: Document, source: SourceRef,
                  method: str) -> FMEARecord | ControlPlanRecord:
    raw: dict[str, str] = {}
    data: dict[str, object] = {}
    for field, value in values.items():
        if kind == DocumentKind.fmea and field in SCORE_FIELDS:
            parsed, original = _parse_score(value)
            data[field] = parsed
            if original is not None:
                raw[field] = original
        else:
            data[field] = clean(value)
    model = FMEARecord if kind == DocumentKind.fmea else ControlPlanRecord
    return model(project_id=doc.project_id, document_id=doc.id, source=source, extraction_method=method,
                 raw_values=raw, **data)


def _table_method(cols: list[ColumnMapping]) -> str:
    applied = {c.method for c in cols if c.status in ("accepted", "confirmed") and c.field}
    if "engineer" in applied:
        return "table_engineer_mapping"
    if "gemini" in applied:
        return "table_gemini_mapping"
    if "template_memory" in applied:
        return "table_template_memory"
    return "table_rules"


def extract_document(doc: Document, data: bytes, file_type: str, llm: GeminiClient | None,
                     memory: dict[str, str | None] | None = None,
                     overrides: list[ColumnMapping] | None = None,
                     agent_proposals: AgentProposals | None = None, agent_provenance: Provenance | None = None):
    """Parse + interpret + extract. Returns (records, ExtractionSummary, column mappings)."""
    started = time.perf_counter()
    kind = doc.kind
    parsed = parse_document(data, file_type, header_scorer(kind))
    summary = ExtractionSummary(warnings=list(parsed.warnings))
    records: list[FMEARecord | ControlPlanRecord] = []
    all_cols: list[ColumnMapping] = []
    methods: set[str] = set()
    fallback: str | None = None
    by_table: dict[str, dict[int, ColumnMapping]] = {}
    for o in overrides or []:
        by_table.setdefault(o.table, {})[o.column] = o
    core_found: set[str] = set()
    seen_headers: dict[tuple, list[ColumnMapping]] = {}

    for table in parsed.tables:
        signature = tuple(table.header)
        if signature in seen_headers and table.key not in by_table:
            # Same header as an earlier table (continuation page): reuse that interpretation, reviewed once.
            cols = seen_headers[signature]
        else:
            cols, fb = propose_mapping(kind, table, llm, memory, by_table.get(table.key), agent_proposals)
            fallback = fallback or fb
            all_cols.extend(cols)
            seen_headers[signature] = cols
        applied = {c.column: c.field for c in cols if c.status in ("accepted", "confirmed") and c.field}
        for c in cols:
            summary.column_mapping[f"{table.location} › {c.header or f'column {c.column + 1}'}"] = \
                applied.get(c.column)
        if not CORE_FIELDS[kind] & set(applied.values()):
            if any(c.status == "needs_review" for c in cols):
                summary.review_reasons.append(f"{table.location}: no {'/'.join(sorted(CORE_FIELDS[kind]))} column "
                                              "could be identified automatically; review the column mapping")
            else:
                summary.warnings.append(f"{table.location}: skipped, no {'/'.join(CORE_FIELDS[kind])} column found")
            continue
        core_found |= CORE_FIELDS[kind] & set(applied.values())
        method = _table_method(cols)
        methods.add(method)
        header_norms = {norm(h) for h in table.header if h}
        for row in table.rows:
            values: dict[str, str | None] = {}
            for i, field in applied.items():
                cell = row.cells[i] if i < len(row.cells) else None
                if cell:
                    values[field] = f"{values[field]}; {cell}" if values.get(field) else cell
            if sum(1 for v in values.values() if v) < 2:
                continue  # blank, footer or signature rows
            if {norm(v) for v in values.values() if v} <= header_norms | {norm(p) for h in table.header if h
                                                                          for p in h.split(GROUP_SEP)}:
                continue  # repeated header row on a continuation page
            source = SourceRef(document_id=doc.id, document_name=doc.filename, page=row.page,
                               table_index=row.table_index, sheet=row.sheet, row=row.row, text=row.text[:1500])
            records.append(_build_record(kind, values, doc, source, method))

    if not records and file_type == "pdf" and not parsed.tables:
        if llm is None:
            summary.warnings.append("No tables found. Free-text PDF extraction requires Gemini (not configured).")
        else:
            try:
                text_records, warns = gemini_extract_text(llm, parsed, kind)
                summary.warnings.extend(warns)
                for rec in text_records:
                    source = SourceRef(document_id=doc.id, document_name=doc.filename, page=rec.pop("_page"),
                                       text=rec.pop("_quote"))
                    records.append(_build_record(kind, rec, doc, source, "gemini_text"))
                methods.add("gemini_text")
            except LLMError as exc:
                fallback = str(exc)
                summary.warnings.append("Gemini text extraction failed")

    review_cols = [c for c in all_cols if c.status == "needs_review"]
    if review_cols:
        summary.review_reasons.append(
            f"{len(review_cols)} column(s) need engineer review: "
            + ", ".join(f"'{c.header or 'column ' + str(c.column + 1)}'" for c in review_cols[:6]))
    missing_core = CORE_FIELDS[kind] - core_found
    if records and missing_core and kind == DocumentKind.control_plan and len(missing_core) == len(CORE_FIELDS[kind]):
        summary.review_reasons.append("No characteristic or control-method column was identified")
    summary.needs_review = bool(summary.review_reasons)
    summary.record_count = len(records)
    summary.method = ",".join(sorted(methods)) or "none"
    uses_gemini = any(m in methods for m in ("table_gemini_mapping", "gemini_text"))
    if uses_gemini and agent_provenance is not None:
        summary.provenance = agent_provenance
    elif uses_gemini and llm is not None:
        summary.provenance = llm.provenance()
    else:
        summary.provenance = Provenance(provider="deterministic", fallback_reason=fallback)
    summary.duration_ms = int((time.perf_counter() - started) * 1000)
    return records, summary, all_cols


# ---------------------------------------------------------------------------
# Document type detection (FMEA vs control plan) from the header rows
# ---------------------------------------------------------------------------

_SHARED_FIELDS = set(FMEA_FIELDS) & set(CONTROL_PLAN_FIELDS)  # id, process step, component: in both


def _header_rows(data: bytes, file_type: str, max_rows: int = 25) -> list[list[str]]:
    """Candidate header rows: the top rows of the first tables (PDF) or sheets (Excel). Cheap: no full parse."""
    rows: list[list[str]] = []
    if file_type == "pdf":
        import pymupdf

        from .parsing import join_wrapped_identifier

        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            for page in list(pdf)[:2]:
                try:
                    tables = page.find_tables().tables
                except Exception:
                    continue
                for t in tables[:2]:
                    for row in t.extract()[:4]:
                        rows.append([clean(join_wrapped_identifier(c)) or "" for c in row])
    elif file_type == "xlsx":
        import io

        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        for ws in wb.worksheets[:3]:
            for row in ws.iter_rows(max_row=max_rows, values_only=True):
                rows.append([clean(c) or "" for c in row])
    return rows


def detect_kind(data: bytes, file_type: str) -> tuple[DocumentKind | None, dict[str, list[str]]]:
    """Which document type the header rows describe, from type-specific columns only.

    Returns (kind or None when unclear, {kind: matched type-specific fields}). Any three consecutive rows are
    scored together so grouped (two-row) headers count. A kind is returned only with a clear margin.
    """
    try:
        rows = _header_rows(data, file_type)
    except Exception:  # unreadable here: the extraction job reports the real error
        return None, {}
    best: dict[DocumentKind, set[str]] = {k: set() for k in DocumentKind}
    for i in range(len(rows)):
        window = [c for r in rows[i:i + 3] for c in r if c and len(c) < 120]
        for k in DocumentKind:
            found = {map_header(c, k) for c in window} - {None, IGNORE} - _SHARED_FIELDS
            if len(found) > len(best[k]):
                best[k] = found
    f, c = len(best[DocumentKind.fmea]), len(best[DocumentKind.control_plan])
    evidence = {k.value: sorted(v) for k, v in best.items()}
    if f >= 3 and f >= c + 2:
        return DocumentKind.fmea, evidence
    if c >= 3 and c >= f + 2:
        return DocumentKind.control_plan, evidence
    return None, evidence
