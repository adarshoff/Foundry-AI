# Demo guide (≈ 6 minutes)

Scenario: **front brake corner module, line 3** (synthetic). Files are in `data/demo/`:

| Asset | File | Format exercised |
|---|---|---|
| A — Process FMEA | `PFMEA_BrakeCornerModule_RevA.xlsx` | title rows above the header, merged process-step cells |
| B — Control plan, rev A | `ControlPlan_BrakeCornerModule_RevA.pdf` | ruled PDF table |
| B′ — Control plan, rev B | `ControlPlan_BrakeCornerModule_RevB.pdf` | revision after corrective actions |
| C — 3D assembly | `brake_corner_module.glb` + `component_mapping.json` | 10 named nodes; WSS-600 intentionally unmapped |

Built-in scenarios (reference labels in `data/evaluation/reference/brake_corner_demo/reference.json`):

| FM | Scenario | Expected |
|---|---|---|
| FM-002 | stud seating: fully documented control | Documented coverage |
| FM-005 | dust-shield clip: **no control at all** | No matching control |
| FM-003 | bolt torque: torque monitoring exists, **no limits and no reaction plan** | Potentially inadequate |
| FM-007 | grease quantity: reaction plan missing | Potentially inadequate |
| FM-001 | bearing seating: reaction plan "Inform as required" | Requires review |
| FM-008 | mounting face: acceptance criterion "OK" | Requires review |
| FM-006 | connector latch: control documented at OP70, failure at OP60 | Requires review |
| FM-004 | "lateral runout" vs "rotor face wobble (TIR)": **different terminology** | Documented coverage |
| FM-009 | "insufficient tightening force" vs "assembly torque verification" | Documented coverage |

## Script

1. **Upload.** On *Projects*, click **Load demo project**. This runs the same upload pipeline as user files.
   Optionally show *Documents* → *Upload & extract* with the two files.
2. **Extraction.** On *Documents*, show 9 FMEA and 8 control-plan records. Open *column mapping*, point to the
   sheet/row and page/row references, and correct a cell to show the tracked correction. With Gemini enabled,
   the extraction provenance badge reads Gemini when it interpreted unrecognised headers.
3. **Gaps detected.** The *Dashboard* shows 9 failure modes, 6 potential gaps and 33.3 % documented coverage, with
   the workflow strip and the audit history.
4. **Non-obvious finding.** On *Risk Audit*, select **FM-003 "Incorrect caliper bracket bolt torque"**. A
   control *does* exist (CP-030 "Torque monitoring by DC nutrunner"), so a keyword check would call it
   covered.
5. **Evidence.** Show the verbatim FMEA row (`PFMEA › row 9`) beside CP-030 (`p.1 › row 4`), with
   *Acceptance criteria* and *Reaction plan* highlighted as **Not documented**, the two blocking checks, the
   explanation, and its provenance. Click the source link to open the original PDF.
6. **3D.** Click **3D view**. The bracket bolts (BLT-410) are highlighted and the rest of the assembly is
   dimmed. Read out the disclaimer: *documented risk, not a detected defect*. Select **FM-006** to show the
   **unmapped** state, then approve `WSS-600 → wheel_speed_sensor` in *Component mapping*.
7. **Graph.** Click **Graph**. The NetworkX subgraph shows component → OP30 → failure mode → cause / control
   (dashed amber = weak) → evidence → corrective action. Click **Show full graph**: FM-005 has no control edge.
8. **Corrective action.** Back on the finding, click **Draft corrective action**. Point out the structured
   draft, the "requires engineering confirmation" list and the validation banner. Edit the text, and optionally
   add a torque value to show it being flagged as *not found in source documents*.
9. **Approve.** Approve it with a comment. The history records who did it and when.
10. **Revalidate.** Open *Corrective Actions* → *Revalidation*, click **Use sample revision B (demo)**, then
    **Re-audit & compare**.
11. **Before/after.** Coverage goes from 33.3 % to 66.7 %. FM-003 is **resolved**, with "Final torque 110-130
    N·m…" and the reaction plan shown as *newly documented*. FM-005 is resolved by the new CP-055. FM-001,
    FM-006 and FM-008 **remain** open, which shows the platform doesn't simply rubber-stamp a revision.
12. **Metrics.** On *Evaluation & Metrics*, click **Run evaluation**. It shows extraction accuracy, gap
    precision/recall, FP/FN and the confusion data for the hybrid system against the keyword baseline (and the
    LLM-only and Gemini hybrid systems when Vertex is enabled), on the demo **and the held-out set**. All data
    is labelled synthetic.

## Talking points

- Gemini answers *"is this control about this risk?"* and writes explanations. Deterministic rules decide
  whether the documentation is *complete*, so a confident model can't wave a gap through.
- Every claim is traceable: verbatim rows, verified citations, provenance badges, and visible fallbacks.
- Human in the loop: findings and corrective actions are advisory until reviewed. Revalidation verifies the
  documentation, not physical effectiveness.
