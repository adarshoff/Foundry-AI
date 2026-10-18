# How to test a new live run (LED headlamp HL-500, production size)

1. Open the app and create a project, for example "LED Headlamp HL-500".
2. **Intake**: upload `PFMEA_LED_Headlamp_HL500.pdf` (or the `.xlsx`) as *Process FMEA*, then
   `ControlPlan_LED_Headlamp_HL500_RevA.pdf` as *Control plan*. Each takes under a minute.
   The FMEA has a **"Requirement"** column that the terminology rules do not know. This is deliberate: real
   templates differ between companies. The PFMEA may stop at **mapping review**. Open *Column interpretation*,
   set "Requirement" to *not extracted* (or leave it for the Gemini schema-mapping agent), then confirm.
3. Click **Run agent analysis**. With 651 FMEA rows this takes roughly 15-25 minutes; progress is shown
   live ("relation_judge: 240/651 failure modes").
4. **Open findings** and compare with `labels.csv` / `ANSWER_KEY.md`.
5. Confirm a finding, **Draft corrective action** (Gemini), edit if needed, **Approve**.
6. Upload `ControlPlan_LED_Headlamp_HL500_RevB.pdf` as *Control plan* with **Revision of: ...RevA**, then
   **Rework > Revalidation** against the agent run's audit.
7. **Digital Twin**: upload `led_headlamp_hl500.glb` and map each part number to a model part, then approve:

   | Part number | Part | Model part |
   |---|---|---|
   | HL-HSG | housing | housing |
   | HL-LNS | outer lens | outer_lens |
   | HL-BZL | bezel | bezel |
   | HL-RFL | reflector | reflector |
   | HL-LED | LED board | led_board |
   | HL-DRV | driver board | driver_board |
   | HL-HSK | heat sink | heat_sink |
   | HL-SCR | screws | frame_screws |
   | HL-GSK | lens seal | lens_seal |
   | HL-HAR | wiring harness | wiring_harness |
   | HL-CON | connector | connector |
   | HL-VNT | breather vent | vent_membrane |
   | HL-LVM | levelling motor | levelling_motor |
   | HL-LBL | label | label |

   HL-ASM (the whole lamp) has no single part.
8. **Trace**: the knowledge graph of failure modes, causes, controls and actions.

The public demo allows 12 AI or training requests per visitor per hour; this run uses about 6.
