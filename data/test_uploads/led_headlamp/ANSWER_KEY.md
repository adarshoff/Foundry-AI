# Answer key: LED headlamp HL-500 (synthetic test data)

Gaps planted by construction. The live result comes from Gemini and the deterministic checks, so an individual
classification may differ; check it against the evidence the app shows.

| FMEA item | Failure mode | Control plan rev A | Expected finding |
|---|---|---|---|
| HL-01 | Short shot at mounting tab | C-01 part weight, complete | Documented coverage |
| HL-02 | Hard-coat adhesion failure | C-02 cross-hatch, complete | Documented coverage |
| HL-03 | Scratches on outer lens | only C-10 *general* visual inspection | Gap: requires review (general check only) |
| HL-04 | Non-uniform reflector layer | C-03 has **no frequency and no reaction plan** | Gap: potentially inadequate |
| HL-05 | LED misplaced / tombstoned | C-04 AOI, complete | Documented coverage |
| HL-06 | Solder voids under LED pad (S=9) | **no control** | Gap: no matching control |
| HL-07 | Insufficient thermal paste (S=9) | C-05 has **no reaction plan** | Gap: potentially inadequate |
| HL-08 | Lens-to-housing seal leak | C-07 leak test at final test (OP80, other step) | Documented (cross-step control) |
| HL-09 | Lens frame screw torque low | C-06 torque monitoring, complete | Documented coverage |
| HL-10 | Connector terminal not latched | **no control** | Gap: no matching control |
| HL-11 | Vent membrane missing | C-08 vision presence check | Documented coverage |
| HL-12 | Beam pattern out of limits | C-09 photometric test | Documented coverage |

Expected coverage, revision A: about 7-8 of 12 documented. The gaps are HL-03, HL-04, HL-06, HL-07 and HL-10.

**Revision B** adds C-11 X-ray (HL-06), a reaction plan for C-05 (HL-07) and C-12 push-pull (HL-10). Revalidation
should show those three gaps closed and HL-03 / HL-04 still open.

**Camera inspectability (expected):**
* Camera-inspectable: HL-01 short shot, HL-03 scratches, HL-11 missing membrane.
* Not camera-inspectable: HL-06 solder voids (internal; needs X-ray), HL-07 paste, HL-09 torque, HL-12 photometry.
