"""Risk-to-Control knowledge graph (NetworkX).

Component → Process Step → Failure Mode → Cause
Failure Mode → Control (addresses / partially_addresses) → Evidence
Failure Mode → Evidence, Failure Mode → Corrective Action

Only extracted records, audit links and stored corrective actions become nodes:
nothing is generated to fill the picture. Failure modes with no related
control are flagged as ``gap`` rather than connected to placeholder nodes.
"""

from __future__ import annotations

import networkx as nx

from ..schemas import ControlPlanRecord, CorrectiveAction, Finding, FMEARecord, SourceRef
from .text import step_key

NODE_TYPES = ["component", "process_step", "failure_mode", "cause", "control", "evidence", "action", "defect_spec",
              "dataset", "model", "evaluation"]


def _evidence_id(src: SourceRef) -> str:
    return f"ev:{src.document_id}:{src.sheet or src.page}:{src.row}"


def build_graph(findings: list[Finding], fmeas: dict[str, FMEARecord], controls: dict[str, ControlPlanRecord],
                actions: list[CorrectiveAction]) -> nx.DiGraph:
    g = nx.DiGraph()

    def add_evidence(src: SourceRef) -> str:
        eid = _evidence_id(src)
        if eid not in g:
            g.add_node(eid, type="evidence", label=src.label(), text=src.text, source=src.model_dump())
        return eid

    for f in findings:
        fm = fmeas.get(f.fmea_record_id)
        if fm is None:
            continue
        fid = f"fm:{fm.id}"
        g.add_node(fid, type="failure_mode", label=fm.failure_mode or "(failure mode not documented)",
                   record_id=fm.id, key=fm.key, classification=f.classification.value, finding_id=f.id,
                   severity=fm.severity, rpn=f.risk.rpn, high_priority=f.risk.high_priority,
                   gap=f.classification.value != "documented_coverage", component_id=fm.component_id)
        g.add_edge(fid, add_evidence(fm.source), type="documented_in")
        if fm.process_step:
            sid = f"step:{step_key(fm.process_step)}"
            if sid not in g:
                g.add_node(sid, type="process_step", label=fm.process_step)
            g.add_edge(sid, fid, type="has_failure_mode")
            if fm.component_id:
                cid = f"comp:{fm.component_id}"
                g.add_node(cid, type="component", label=fm.component_id, component_id=fm.component_id)
                g.add_edge(cid, sid, type="processed_at")
        elif fm.component_id:
            cid = f"comp:{fm.component_id}"
            g.add_node(cid, type="component", label=fm.component_id, component_id=fm.component_id)
            g.add_edge(cid, fid, type="has_failure_mode")
        if fm.potential_cause:
            cause = f"cause:{fm.id}"
            g.add_node(cause, type="cause", label=fm.potential_cause)
            g.add_edge(fid, cause, type="caused_by")
        for link in f.links:
            if link.relation == "unrelated" or link.control_id not in controls:
                continue
            cp = controls[link.control_id]
            ctl = f"ctl:{cp.id}"
            if ctl not in g:
                g.add_node(ctl, type="control", label=cp.characteristic or cp.control_method or cp.key,
                           record_id=cp.id, key=cp.key, method=cp.control_method,
                           acceptance_criteria=cp.acceptance_criteria, reaction_plan=cp.reaction_plan)
                g.add_edge(ctl, add_evidence(cp.source), type="documented_in")
            primary = link.control_id == f.primary_control_id
            weak = link.relation == "partially_addresses" or (primary and f.classification.value != "documented_coverage")
            g.add_edge(fid, ctl, type=link.relation, control_type=link.control_type, weak=weak,
                       rationale=link.rationale, judged_by=link.judged_by.provider, primary=primary)
    for ca in actions:
        fid = next((f"fm:{f.fmea_record_id}" for f in findings if f.id == ca.finding_id), None)
        if fid and fid in g:
            aid = f"ca:{ca.id}"
            g.add_node(aid, type="action", label=ca.current.proposed_improvement[:120], status=ca.status,
                       action_id=ca.id)
            g.add_edge(fid, aid, type="proposed_action")
    return g


def add_vision(g: nx.DiGraph, specs: list, datasets: list, models: list, feedback: list) -> nx.DiGraph:
    """Engine B relationships, each backed by stored ids:
    failure mode → defect spec (spec.fmea_record_id) → dataset (dataset items carrying that failure-mode id)
    → inspection model (model.dataset_version_id); failure mode → measured feedback ← model."""
    fm_nodes = {d.get("record_id"): n for n, d in g.nodes(data=True) if d.get("type") == "failure_mode"}
    for s in specs:
        fid = fm_nodes.get(s.fmea_record_id)
        if not fid:
            continue
        sid = f"spec:{s.id}"
        g.add_node(sid, type="defect_spec", label=f"{s.defect_category} spec ({s.status})", spec_id=s.id,
                   status=s.status, category=s.defect_category)
        g.add_edge(fid, sid, type="specified_as")
    for d in datasets:
        if d.purpose == "real_test":
            continue
        linked = {i.fmea_record_id for i in d.items if i.fmea_record_id}
        specs_in = [s for s in specs if s.fmea_record_id in linked and f"spec:{s.id}" in g]
        if not specs_in:
            continue
        did = f"ds:{d.id}"
        g.add_node(did, type="dataset", label=f"{d.name} ({len(d.items)} items)", dataset_id=d.id,
                   purpose=d.purpose, synthetic=d.synthetic)
        for s in specs_in:
            g.add_edge(f"spec:{s.id}", did, type="generated_into")
    for m in models:
        did = f"ds:{m.dataset_version_id}"
        if did in g:
            mid = f"mdl:{m.id}"
            g.add_node(mid, type="model", label=m.name, model_id=m.id, approach=m.approach, status=m.status)
            g.add_edge(did, mid, type="trained")
    for fb in feedback:
        fid = fm_nodes.get(fb.fmea_record_id)
        if not fid:
            continue
        nid = f"fb:{fb.id}"
        recall = f"{fb.recall:.0%}" if fb.recall is not None else "n/a"
        g.add_node(nid, type="evaluation", label=f"Real-defect recall {recall} ({fb.detected}/{fb.n_real_defects})",
                   feedback_id=fb.id, adequate=fb.adequate, recall=fb.recall)
        g.add_edge(fid, nid, type="measured_by")
        if f"mdl:{fb.model_id}" in g:
            g.add_edge(f"mdl:{fb.model_id}", nid, type="evaluated_as")
    return g


def focus(g: nx.DiGraph, node: str, depth: int = 2) -> nx.DiGraph:
    if node not in g:
        return g
    keep = set(nx.ego_graph(g.to_undirected(as_view=True), node, radius=depth).nodes)
    # keep the component/step chain above a failure mode even when depth is small
    for anc in nx.ancestors(g, node):
        keep.add(anc)
    return g.subgraph(keep).copy()


def to_payload(g: nx.DiGraph) -> dict:
    nodes = [{"id": n, **{k: v for k, v in d.items()}} for n, d in g.nodes(data=True)]
    edges = [{"id": f"{u}->{v}", "source": u, "target": v, **d} for u, v, d in g.edges(data=True)]
    stats = {
        "nodes": g.number_of_nodes(),
        "edges": g.number_of_edges(),
        "by_type": {t: sum(1 for _, d in g.nodes(data=True) if d.get("type") == t) for t in NODE_TYPES},
        "failure_modes_without_controls": sum(
            1 for n, d in g.nodes(data=True) if d.get("type") == "failure_mode"
            and not any(g.nodes[s].get("type") == "control" for s in g.successors(n))),
        "weak_links": sum(1 for *_, d in g.edges(data=True) if d.get("weak")),
        "connected_subgraphs": nx.number_weakly_connected_components(g) if g.number_of_nodes() else 0,
    }
    return {"nodes": nodes, "edges": edges, "stats": stats}
