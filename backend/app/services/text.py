"""Text utilities shared by extraction, matching and grounding."""

from __future__ import annotations

import re
import unicodedata

_WS = re.compile(r"\s+")
_TOKEN = re.compile(r"[a-z0-9]+")
_STEP_CODE = re.compile(r"\b(?:op|operation|step|st|stn|station|process)\s*[-#.:]?\s*(\d{1,4})\b", re.I)
_LEADING_NUM = re.compile(r"^\s*(\d{1,4})\b")
# numbers optionally followed by an engineering unit (e.g. "45 Nm", "0.1 mm", "25kN", "±2%")
NUMERIC_VALUE = re.compile(
    r"(?<![A-Za-z0-9])[±+-]?\d+(?:[.,]\d+)?\s*(?:-|–|to)?\s*(?:\d+(?:[.,]\d+)?)?\s*"
    r"(?:n[·.]?m|nm|kn|n|mm|µm|um|cm|m|kg|g|°c|°|deg|%|bar|kpa|mpa|psi|s|sec|min|h|hz|rpm|v|a|ppm)?(?![A-Za-z0-9])",
    re.I,
)

STOPWORDS = frozenset(
    "a an and are as at be by for from has have in into is it its of on or per that the this to "
    "was were will with not no all any each every if than then there these those via during after "
    "before potential possible incorrect wrong due".split()
)

# Generic manufacturing-quality synonym groups used ONLY by the local development
# adapter and the hybrid candidate generator. Gemini performs the real semantic
# judgement when available. Groups are domain-general, not tuned to demo rows.
CONCEPT_GROUPS: dict[str, set[str]] = {
    "torque": {"torque", "torquing", "tighten", "tightening", "tightened", "clamp", "clamping",
               "preload", "nutrunner", "fastening", "fasten", "wrench", "angle"},
    "fastener": {"bolt", "bolts", "screw", "screws", "nut", "nuts", "fastener", "fasteners", "stud", "studs"},
    "runout": {"runout", "wobble", "tir", "lateral", "deviation", "flatness", "parallelism", "warp", "warpage"},
    "press": {"press", "pressing", "pressed", "pressfit", "interference", "insertion", "insert", "inserted"},
    "force": {"force", "load", "kn", "pressure"},
    "seating": {"seat", "seated", "seating", "flush", "bottomed", "height", "depth", "position", "positioned"},
    "presence": {"missing", "presence", "absent", "omitted", "present", "count", "detect"},
    "latch": {"latch", "latched", "engaged", "engage", "lock", "locked", "click", "retention", "clip", "clipped"},
    "connector": {"connector", "connection", "plug", "harness", "terminal"},
    "contamination": {"contamination", "contaminated", "dirt", "debris", "particle", "particles",
                      "cleanliness", "clean", "foreign"},
    "lubrication": {"grease", "greased", "lubricant", "lubrication", "lube", "oil"},
    "quantity": {"quantity", "amount", "weight", "volume", "dose", "dosing", "insufficient", "excess", "excessive"},
    "dimension": {"dimension", "diameter", "length", "width", "thickness", "gauge", "gage", "caliper", "micrometer"},
    "thread": {"thread", "threads", "threaded", "cross", "crossthread", "stripped"},
    "leak": {"leak", "leakage", "seal", "sealing", "tightness"},
    "damage": {"damage", "damaged", "scratch", "scratches", "scratched", "dent", "dents", "deformation",
               "deformed", "burr", "burrs", "scuff", "gouge"},
    "orientation": {"orientation", "orientated", "oriented", "reversed", "inverted", "misaligned", "alignment", "aligned"},
    "weld": {"weld", "welding", "welded", "nugget", "spatter"},
    "label": {"label", "labelling", "labeling", "marking", "barcode", "traceability"},
    "surface": {"surface", "finish", "roughness", "coating", "paint", "gloss"},
    "appearance": {"appearance", "cosmetic", "visual", "visible", "vision", "camera", "boundary"},
    "moisture": {"moisture", "humidity", "dry", "drying", "dryer", "dried", "wet", "hydrolysis"},
    "crack": {"crack", "cracks", "cracked", "cracking", "fracture", "fractured", "split", "break", "broken"},
    "burn": {"burn", "burnt", "burned", "scorch", "scorched", "discoloration", "discolouration", "discolored",
             "discoloured", "dieseling", "yellowing", "black", "streak", "streaks"},
    "fill": {"short", "shot", "fill", "filling", "incomplete", "underfill", "unfilled"},
    "void": {"sink", "void", "voids", "bubble", "bubbles", "porosity", "pores", "blister"},
    "flash": {"flash", "excess", "overflow", "parting"},
    "thermal": {"temperature", "heat", "heating", "cooling", "cool", "melt", "overheating", "thermal"},
    "moulding": {"mold", "mould", "molding", "moulding", "molded", "moulded", "injection", "gate", "runner", "sprue", "cavity",
                 "ejector", "ejection"},
    "handling": {"handling", "transport", "packaging", "tray", "trays", "dunnage"},
}
_TOKEN_TO_CONCEPT = {tok: concept for concept, toks in CONCEPT_GROUPS.items() for tok in toks}

DETECTION_WORDS = {"inspect", "inspection", "check", "checked", "measure", "measurement", "gauge", "gage",
                   "verify", "verification", "monitor", "monitoring", "test", "testing", "audit", "camera",
                   "vision", "sensor", "detect", "detection", "indicator", "cmm", "tir", "visual"}
PREVENTION_WORDS = {"poka", "yoke", "pokayoke", "error", "proof", "fixture", "maintenance", "training",
                    "interlock", "standard", "work", "instruction", "preventive", "design", "setup"}


def clean(value: object) -> str | None:
    """Normalise a raw cell value. Empty/blank values become ``None`` (never invented)."""
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", str(value)).replace(" ", " ")
    text = _WS.sub(" ", text).strip()
    return text or None


def norm(text: str | None) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", text or "").lower()).strip()


def tokens(text: str | None) -> list[str]:
    return [t for t in _TOKEN.findall(norm(text)) if t not in STOPWORDS and len(t) > 1]


def concepts(text: str | None) -> set[str]:
    return {_TOKEN_TO_CONCEPT[t] for t in tokens(text) if t in _TOKEN_TO_CONCEPT}


def stem(token: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            return token[: -len(suffix)]
    return token


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def step_key(step: str | None) -> str | None:
    """Canonical process-step key: 'OP 30 – Bolt tightening' -> '30'; otherwise normalised text."""
    if not step:
        return None
    m = _STEP_CODE.search(step) or _LEADING_NUM.match(step)
    if m:
        return str(int(m.group(1)))
    return norm(step)


def contains_phrase(text: str | None, phrases: list[str]) -> str | None:
    """Return the vague phrase that ``text`` consists of / starts with, if any."""
    t = norm(text).strip(" .;:")
    if not t:
        return None
    for phrase in sorted(phrases, key=len, reverse=True):
        p = norm(phrase)
        if t == p or re.search(rf"(^|\b){re.escape(p)}(\b|$)", t):
            # Only treat as vague when the phrase dominates the text (short statements).
            if t == p or len(tokens(t)) <= len(tokens(p)) + 4:
                return phrase
    return None


def has_measurable_value(text: str | None) -> bool:
    return bool(text and re.search(r"\d", text))


def quote_in(quote: str | None, *sources: str | None) -> bool:
    """Citation check: is the quote (whitespace/case-insensitive) present in any source?"""
    q = norm(quote).strip(" .\"'")
    if len(q) < 3:
        return False
    return any(q in norm(s) for s in sources if s)


def unsupported_values(text: str | None, evidence: str | None) -> list[str]:
    """Numeric values in ``text`` whose number does not occur (as a whole number) in ``evidence``."""
    ev = norm(evidence)
    out = []
    for value in numeric_values(text):
        number = re.search(r"\d+(?:[.,]\d+)?", value)
        if number and not re.search(rf"(?<![\d.,]){re.escape(number.group(0))}(?![\d]|[.,]\d)", ev):
            out.append(value)
    return out


def numeric_values(text: str | None) -> list[str]:
    out = []
    for m in NUMERIC_VALUE.finditer(text or ""):
        value = m.group(0).strip()
        if re.search(r"\d", value):
            out.append(value)
    return out
