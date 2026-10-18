# Answer key: LED headlamp HL-500 (synthetic test data)

| Document | Size |
|---|---|
| PFMEA (`PFMEA_LED_Headlamp_HL500.pdf` / `.xlsx`) | **106 A4 pages**, 651 rows = 348 failure modes x their causes |
| Control plan rev A | **108 A4 pages**, 684 rows (product characteristics, process parameters, general checks) |
| Control plan rev B | **116 A4 pages**, 709 rows |

Expected findings per failure mode, by construction (every cause row of a failure mode has the same expected
finding): documented **227**, incomplete **51**, no control
**52**, general check only **18**. That is 121 gaps out of
348 failure modes.

Revision B closes **71** of the 121 gaps. Revalidation should show them closed.

`labels.csv` lists every FMEA row, so you can sort and filter it in Excel:
* the expected finding;
* the control-plan reference in revision A;
* whether the gap is closed in revision B;
* whether the failure mode is camera-inspectable.

In Foundry, "incomplete" appears as *potentially inadequate*, "no control" as *no matching control*, and "general
check only" as *requires review* or *potentially inadequate*.

The live result comes from Gemini plus deterministic checks, and an individual finding can differ. Check it
against the evidence the app shows. Each FMEA row (one cause) is a record, so the app reports 651 findings.
