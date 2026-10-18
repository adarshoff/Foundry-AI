# How to test a new live run (LED headlamp HL-500)

1. Open the app and create a project, for example "LED Headlamp HL-500".
2. **Intake**: upload `PFMEA_LED_Headlamp_HL500.xlsx` as *Process FMEA*, then
   `ControlPlan_LED_Headlamp_HL500_RevA.pdf` as *Control plan*. The column names differ from the samples. Check
   the *Column interpretation* panel; any column the rules cannot place is sent to Gemini or to you for review.
3. Click **Run agent analysis** (about 1-2 minutes), then **Open findings**. Compare with `ANSWER_KEY.md`.
4. Confirm a finding, **Draft corrective action** (Gemini), edit if needed, **Approve**.
5. Upload `ControlPlan_LED_Headlamp_HL500_RevB.pdf` as *Control plan* with **Revision of: ...RevA**, then in
   **Rework > Revalidation** compare against the first run. HL-06, HL-07 and HL-10 should close.
6. **Digital Twin**: upload `led_headlamp_hl500.glb`, then map each part number to a model part and approve it:

   | Part number | Model part |
   |---|---|
   | HL-HSG | housing |
   | HL-LNS | outer_lens |
   | HL-RFL | reflector |
   | HL-LED | led_board |
   | HL-HSK | heat_sink |
   | HL-GSK | lens_seal |
   | HL-SCR | frame_screws |
   | HL-CON | connector |
   | HL-VNT | vent_membrane |

   Findings then colour the 3D parts. HL-ASM (the whole lamp) has no single part.
7. **Trace**: the knowledge graph links failure modes, causes, controls and actions.
