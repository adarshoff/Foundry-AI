"""Proposed links between document component IDs and the nodes of an uploaded 3D model (GLB).

A proposal is evidence-based and never final: it is stored with status "proposed" and appears in the 3D view
only after an engineer approves it. For each component ID the FMEA failure modes and control-plan
characteristics that mention it are collected. A node is proposed when its name words ("outer_lens" -> outer,
lens) appear in those texts. Score = mean over the node's words of the share of the component's texts that contain
the word. The best node must clearly beat the runner-up.
"""

from __future__ import annotations

import json
import re
import struct

from ..db import Database
from ..schemas import ComponentMapping, ControlPlanRecord, Document, DocumentKind, FMEARecord
from .text import stem, tokens

MIN_SCORE = 0.25
MIN_MARGIN = 0.15


def glb_node_names(data: bytes) -> list[str]:
    """Named nodes (falling back to mesh names) from a binary glTF, without a 3D library."""
    if len(data) < 20 or data[:4] != b"glTF":
        return []
    chunk_len, chunk_type = struct.unpack_from("<II", data, 12)
    if chunk_type != 0x4E4F534A:  # "JSON"
        return []
    doc = json.loads(data[20:20 + chunk_len].decode("utf-8"))
    names = [n.get("name") for n in doc.get("nodes", []) if n.get("name") and "mesh" in n]
    names = names or [m.get("name") for m in doc.get("meshes", []) if m.get("name")]
    return sorted(dict.fromkeys(n for n in names if n))


def _words(name: str) -> set[str]:
    return {stem(t) for t in tokens(re.sub(r"[_\-.]+", " ", name)) if len(t) > 1}


def _component_texts(db: Database, project_id: str) -> dict[str, list[set[str]]]:
    texts: dict[str, list[set[str]]] = {}
    for doc in db.list(Document, project_id=project_id):
        model = FMEARecord if doc.kind == DocumentKind.fmea else ControlPlanRecord
        for r in db.list(model, parent_id=doc.id):
            if not r.component_id:
                continue
            # Operation names ("Driver and wiring harness assembly") name several parts: not used.
            parts = (r.failure_mode, r.defect_location) if isinstance(r, FMEARecord) else (r.characteristic,)
            texts.setdefault(r.component_id.strip(), []).append(
                {stem(t) for t in tokens(" ".join(p for p in parts if p))})
    return texts


def propose_mappings(db: Database, project_id: str, nodes: list[str], actor: str = "system") -> list[ComponentMapping]:
    """Store a "proposed" mapping for each component with a clear best node. Existing mappings are kept."""
    existing = {m.component_id for m in db.list(ComponentMapping, project_id=project_id)}
    node_words = {n: _words(n) for n in nodes}
    created = []
    for comp, texts in _component_texts(db, project_id).items():
        if comp in existing or not texts:
            continue
        scored = []
        for node, words in node_words.items():
            if not words:
                continue
            if node.lower() == comp.lower():
                scored.append((1.0, node, [comp]))
                continue
            share = {w: sum(w in t for t in texts) / len(texts) for w in words}
            scored.append((sum(share.values()) / len(words), node, [w for w, v in share.items() if v > 0]))
        scored.sort(reverse=True)
        if not scored or scored[0][0] < MIN_SCORE:
            continue
        if len(scored) > 1 and scored[0][0] - scored[1][0] < MIN_MARGIN:
            continue  # ambiguous: left for the engineer
        score, node, hits = scored[0]
        m = ComponentMapping(project_id=project_id, component_id=comp, mesh_name=node, status="proposed",
                             label=f"Proposed: '{', '.join(hits)}' found in {round(score * 100)} % of the "
                                   f"{len(texts)} document rows for {comp}")
        db.put(m)
        created.append(m)
    return created
