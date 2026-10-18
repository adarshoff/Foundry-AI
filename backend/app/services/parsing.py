"""Raw document parsing: PDF (PyMuPDF) and Excel (openpyxl) into located tables.

This layer is purely deterministic. It preserves sheet names, Excel row numbers,
PDF page numbers and table/row indices so every extracted record can be traced
back to its exact origin.
"""

from __future__ import annotations

import copy
import hashlib
import io
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from .text import clean


@dataclass
class RawRow:
    cells: list[str | None]
    page: int | None = None
    table_index: int | None = None
    sheet: str | None = None
    row: int | None = None

    @property
    def text(self) -> str:
        return " | ".join(c for c in self.cells if c)


@dataclass
class RawTable:
    header: list[str | None]
    rows: list[RawRow]
    sheet: str | None = None
    page: int | None = None
    table_index: int | None = None
    header_row: int | None = None
    # vocabulary = header recognised by known terminology; structural = chosen by table shape only (every column
    # then needs interpretation by Gemini or an engineer)
    header_method: str = "vocabulary"
    header_rows: int = 1

    @property
    def location(self) -> str:
        if self.sheet is not None:
            return f"sheet '{self.sheet}' (header row {self.header_row})"
        return f"page {self.page} table {self.table_index}"

    @property
    def key(self) -> str:
        """Stable identifier of the table inside its document (used to store column mappings)."""
        if self.sheet is not None:
            return f"sheet:{self.sheet}"
        return f"page:{self.page}:table:{self.table_index}"


@dataclass
class ParsedDocument:
    file_type: str
    tables: list[RawTable] = field(default_factory=list)
    page_texts: list[tuple[int, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


HeaderScorer = Callable[[list[str | None]], int]


class ParseError(ValueError):
    pass


GROUP_SEP = " › "


def combine_header_rows(group: list[str | None], sub: list[str | None], carry_forward: bool) -> list[str | None]:
    """Combine a group-header row with the sub-header row below it ("Current Controls › Prevention").

    ``carry_forward`` extends a group label to the right over empty cells (PDF tables report a horizontally
    merged cell only in its first column); it only carries while the group cell itself spans sub-headers.
    """
    width = max(len(group), len(sub))
    group = list(group) + [None] * (width - len(group))
    sub = list(sub) + [None] * (width - len(sub))
    out: list[str | None] = []
    current: str | None = None
    for g, s in zip(group, sub):
        if g:
            current = g if s else None
        elif carry_forward and current and s:
            g = current
        else:
            current = None
        if g and s and g != s:
            out.append(f"{g}{GROUP_SEP}{s}")
        else:
            out.append(s or g)
    return out


def _structural_score(cells: list[str | None]) -> int:
    """Shape-only header score: short, non-numeric text cells."""
    return sum(1 for c in cells if c and len(c) <= 60 and not any(ch.isdigit() for ch in c[:3]))


def detect_header(grid: list[list[str | None]], header_score: HeaderScorer, *, scan_rows: int,
                  carry_forward: bool) -> tuple[int, int, list[str | None], str] | None:
    """Find the header in the first ``scan_rows`` rows.

    Returns (first header row index, number of header rows, header cells, method) or None. A two-row header
    is chosen only when combining the rows identifies strictly more distinct schema fields than either row.
    """
    best: tuple[float, int, int, list[str | None]] | None = None
    limit = min(len(grid), scan_rows)
    for r in range(limit):
        single = grid[r]
        score = header_score(single)
        if best is None or score > best[0]:
            best = (score, r, 1, single)
        if r + 1 < len(grid):
            combined = combine_header_rows(grid[r], grid[r + 1], carry_forward)
            cscore = header_score(combined)
            if cscore > max(score, header_score(grid[r + 1])) and cscore > best[0]:
                best = (cscore, r, 2, combined)
    if best is not None and best[0] >= 2:
        return best[1], best[2], best[3], "vocabulary"
    # Structural fallback for unfamiliar terminology: the first row that looks like a header (>= 3 short text
    # cells) and is followed by data. All of its columns then require interpretation.
    for r in range(limit - 1):
        if _structural_score(grid[r]) >= 3 and any(grid[r + 1]):
            return r, 1, grid[r], "structural"
    return None


_CACHE: OrderedDict[tuple, ParsedDocument] = OrderedDict()
_CACHE_SIZE = 6
_cache_lock = threading.Lock()


def parse_document(data: bytes, file_type: str, header_score: HeaderScorer) -> ParsedDocument:
    """Parse a stored document. Results for identical bytes are cached (a 100-page PDF takes about a minute and
    the upload, re-extraction and agent workflow parse the same file); callers get their own copy."""
    key_part = getattr(header_score, "cache_key", None)
    key = (hashlib.sha256(data).hexdigest(), file_type, key_part) if key_part else None
    if key is not None:
        with _cache_lock:
            hit = _CACHE.get(key)
            if hit is not None:
                _CACHE.move_to_end(key)
                return copy.deepcopy(hit)
    if file_type == "pdf":
        parsed = parse_pdf(data, header_score)
    elif file_type == "xlsx":
        parsed = parse_xlsx(data, header_score)
    else:
        raise ParseError(f"Unsupported file type: {file_type}")
    if key is not None:
        with _cache_lock:
            _CACHE[key] = copy.deepcopy(parsed)
            while len(_CACHE) > _CACHE_SIZE:
                _CACHE.popitem(last=False)
    return parsed


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------


def parse_xlsx(data: bytes, header_score: HeaderScorer, scan_rows: int = 25) -> ParsedDocument:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:
        raise ParseError(f"Could not open workbook: {type(exc).__name__}") from exc

    doc = ParsedDocument("xlsx")
    for ws in wb.worksheets:
        if ws.max_row < 2 or ws.max_column < 2:
            doc.warnings.append(f"Sheet '{ws.title}' skipped: no tabular content")
            continue
        # Merged cells: the value applies to every cell in the merged range
        # (FMEAs commonly merge the process-step cell over several rows).
        merged: dict[tuple[int, int], object] = {}
        for rng in ws.merged_cells.ranges:
            value = ws.cell(rng.min_row, rng.min_col).value
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    merged[(r, c)] = value

        def cell(r: int, c: int) -> str | None:
            return clean(merged.get((r, c), ws.cell(r, c).value))

        width = ws.max_column
        top = [[cell(r, c) for c in range(1, width + 1)] for r in range(1, min(ws.max_row, scan_rows + 1) + 1)]
        found = detect_header(top, header_score, scan_rows=scan_rows, carry_forward=False)
        if found is None:
            doc.warnings.append(f"Sheet '{ws.title}' skipped: no recognisable header row")
            continue
        start, n_rows, header, method = found
        header_row = start + n_rows  # 1-based Excel row number of the last header row
        rows = []
        for r in range(header_row + 1, ws.max_row + 1):
            cells = [cell(r, c) for c in range(1, width + 1)]
            if not any(cells):
                continue
            rows.append(RawRow(cells, sheet=ws.title, row=r))
        if rows:
            doc.tables.append(RawTable(header, rows, sheet=ws.title, header_row=header_row, header_method=method,
                                       header_rows=n_rows))
            if method == "structural":
                doc.warnings.append(f"Sheet '{ws.title}': header terminology not recognised; column "
                                    "interpretation requires review")
    return doc


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


_ID_HEAD = re.compile(r"^(?=\S*[A-Za-z])(?=\S*(\d|[-_./]$))\S+$")  # letters with digits, or ends in - _ . /
_ID_TAIL = re.compile(r"^(?=.*\d)[0-9A-Z._/-]+$")
_CODE_HEAD = re.compile(r"^[A-Z0-9]+(?:[-_./][A-Z0-9]+)+$")  # upper-case code with a separator: 'HL-HS'
_CODE_TAIL = re.compile(r"^[A-Z0-9]{1,3}$")


def join_wrapped_identifier(cell: object) -> object:
    r"""Undo a line wrap inside an identifier cell: 'PF-000\n1' -> 'PF-0001', 'HL-HS\nG' -> 'HL-HSG'.

    Narrow PDF columns wrap codes onto a second line, which would otherwise read as 'PF-000 1'. Lines are joined
    without a space only when
    * the first is a code fragment (letters with digits, or ending in - _ . /) and the next holds only digits /
      capitals / separators with at least one digit, or
    * the first is an upper-case code with a separator and the next is a short (1-3 character) code ending.
    So 'OP20\nInjection', 'OP\n20' and number pairs like '40\n50' are untouched.
    """
    if not isinstance(cell, str) or "\n" not in cell:
        return cell
    lines = [ln.strip() for ln in cell.split("\n")]
    out = [lines[0]]
    for ln in lines[1:]:
        if (_ID_HEAD.match(out[-1]) and _ID_TAIL.match(ln)) or (_CODE_HEAD.match(out[-1]) and _CODE_TAIL.match(ln)):
            out[-1] += ln
        else:
            out.append(ln)
    return "\n".join(out)


def parse_pdf(data: bytes, header_score: HeaderScorer) -> ParsedDocument:
    import pymupdf as fitz

    try:
        pdf = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ParseError(f"Could not open PDF: {type(exc).__name__}") from exc
    if pdf.needs_pass:
        raise ParseError("Encrypted PDFs are not supported")

    doc = ParsedDocument("pdf")
    previous_header: list[str | None] | None = None
    previous_method = "vocabulary"
    for page_index, page in enumerate(pdf, start=1):
        doc.page_texts.append((page_index, page.get_text("text")))
        try:
            found = page.find_tables()
        except Exception:
            doc.warnings.append(f"Table detection failed on page {page_index}")
            continue
        for t_index, table in enumerate(found.tables, start=1):
            grid = [[clean(join_wrapped_identifier(c)) for c in row] for row in table.extract()]
            grid = [row for row in grid if any(row)]
            if not grid:
                continue
            found = detect_header(grid[:3], header_score, scan_rows=2, carry_forward=True)
            if found is not None and found[0] == 0 and (found[3] == "vocabulary" or previous_header is None):
                _, n_rows, header, method = found
                body = grid[n_rows:]
                previous_header, previous_method = header, method
            elif previous_header is not None and len(grid[0]) == len(previous_header):
                header, body, method, n_rows = previous_header, grid, previous_method, 0  # continuation page
            else:
                doc.warnings.append(f"Page {page_index} table {t_index} skipped: no recognisable header")
                continue
            rows = [RawRow(cells, page=page_index, table_index=t_index, row=i)
                    for i, cells in enumerate(body, start=1)]
            if rows:
                doc.tables.append(RawTable(header, rows, page=page_index, table_index=t_index,
                                           header_method=method, header_rows=n_rows))
    if not any(text.strip() for _, text in doc.page_texts):
        doc.warnings.append("PDF contains no extractable text (scanned images are not supported)")
    return doc
