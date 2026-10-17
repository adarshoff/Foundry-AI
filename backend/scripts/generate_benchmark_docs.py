"""Generate the documents and manifest of the MVTec AD capsule BENCHMARK project.

The benchmark exists only for controlled evaluation of the visual-inspection pipeline on real, held-out defects.
Its FMEA and control plan are ordinary sample documents written by the Foundry developers for the public
capsule product (not supplied by MVTec); they go through the same upload pipeline as any user's documents.

The image data is NOT redistributed: it is downloaded by scripts/fetch_benchmark_data.py into the gitignored
data/benchmarks/_cache folder (MVTec AD, CC BY-NC-SA 4.0, non-commercial use).

The image regions below were drawn from NORMAL TRAINING images only (the capsule is held in a fixed fixture
position); defect test images were not used to define them.

Run:  python scripts/generate_benchmark_docs.py
"""

from __future__ import annotations

import json
from pathlib import Path

from generate_sample_data import write_cp_pdf, write_fmea_xlsx

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "benchmarks" / "mvtec_capsule"
STATUS = ("BENCHMARK - images: MVTec AD 'capsule' (real photographs, CC BY-NC-SA 4.0, downloaded separately); "
          "FMEA / control plan: sample documents written by the Foundry developers for this public product.")

# FMEA columns as in the AIAG-4 sample writer:
# ID, step, component, failure mode, effect, S, cause, O, prevention, detection, D, RPN, actions
CAPSULE_FMEA = [
    ["CAP-01", "OP20 Shell dip moulding and drying", "SHELL", "Crack in the capsule shell",
     "Powder leakage; capsule breaks during handling", 8, "Shell over-dried and brittle; low moisture content", 3,
     "Drying room humidity control", "Visual inspection by sampling", 6, None, None],
    ["CAP-02", "OP40 Imprinting", "PRINT", "Faulty or incomplete imprint of the body marking",
     "Product identification error", 7, "Ink starvation on the print roller; print misregistration", 4,
     "Ink level monitoring", "Visual check of print", 5, None, None],
    ["CAP-03", "OP50 Filling and closing", "SHELL", "Poke mark (indentation) in the capsule shell",
     "Weakened shell; cosmetic reject", 5, "Closing pin misaligned", 3, "Pin alignment at set-up",
     "Visual inspection by sampling", 6, None, None],
    ["CAP-04", "OP60 Sorting and conveying", "SHELL", "Scratch on the capsule surface from handling",
     "Cosmetic reject; customer complaint", 4, "Contact with worn conveyor guides", 4, "Guide replacement plan",
     "Visual inspection by sampling", 6, None, None],
    ["CAP-05", "OP50 Filling and closing", "SHELL", "Squeezed (deformed) capsule after closing",
     "Capsule jams in blister machine", 6, "Excessive closing force", 3, "Closing force set-point",
     "Closed length check", 4, None, None],
    ["CAP-06", "OP50 Filling and closing", "FILL", "Fill weight below specification", "Under-dosing", 9,
     "Dosing disc wear", 2, "Dosing disc inspection", "Checkweigher", 2, None, None],
]

CAPSULE_CP = [
    ["CP-20", "OP20 Shell dip moulding and drying", "SHELL", "Shell moisture content", "Loss-on-drying test",
     "13.0 - 16.0 %", "3 samples per batch", "QC lab", "Hold batch; re-condition; re-test", "Moisture balance"],
    ["CP-40", "OP40 Imprinting", "PRINT", "Imprint legibility", "Visual check against print standard",
     "Complete and legible print per standard PS-500", "20 capsules per hour", "Operator",
     "Stop printer; segregate since last good check; 100 % sort", None],
    ["CP-50", "OP50 Filling and closing", "SHELL", "Closed capsule length", "Caliper measurement",
     "21.4 +/- 0.3 mm", "5 capsules every 30 min", "Operator", "Adjust closing station; segregate since last check",
     "Digital caliper"],
    ["CP-51", "OP50 Filling and closing", "FILL", "Fill weight", "Checkweigher", "500 mg +/- 5 %", "100 %",
     "Automatic", "Automatic reject; investigate after 3 consecutive rejects", "Checkweigher CW-5"],
    ["CP-60", "OP60 Sorting and conveying", "SHELL", "Visual appearance", "Visual inspection", "AQL 0.65",
     "per lot", "QC inspector", "Reject lot", None],
]

# Normalised polygons on the fixture image (x, y in [0, 1]).
SHELL = [[0.07, 0.33], [0.95, 0.33], [0.95, 0.65], [0.07, 0.65]]
IMPRINT = [[0.55, 0.41], [0.91, 0.41], [0.91, 0.59], [0.55, 0.59]]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fmea, cp = "PFMEA_HardCapsule_MVTec.xlsx", "ControlPlan_HardCapsule_MVTec.pdf"
    write_fmea_xlsx(OUT / fmea, CAPSULE_FMEA, "Process FMEA - Hard gelatin capsule (benchmark sample document)")
    write_cp_pdf(OUT / cp, CAPSULE_CP, "Control Plan - Hard gelatin capsule (benchmark sample document)", "A")
    manifest = {
        "id": "mvtec_capsule",
        "name": "Benchmark: Hard Capsule (MVTec AD real defects)",
        "product": "Printed two-piece hard capsule",
        "description": "Controlled evaluation project. Real normal and defective capsule photographs from the public "
                       "MVTec AD dataset (CC BY-NC-SA 4.0); held-out real defects are used only for testing. "
                       "FMEA and control plan are sample documents written for this product.",
        "data_status": STATUS,
        "documents": [{"file": fmea, "kind": "fmea"}, {"file": cp, "kind": "control_plan"}],
        "auto_audit": True,
        "vision": {
            "dataset": {"format": "mvtec", "path": "_cache/mvtec/capsule", "name": "MVTec AD - capsule",
                        "license": "CC BY-NC-SA 4.0 (non-commercial)",
                        "citation": "Bergmann et al., MVTec AD, CVPR 2019 / IJCV 2021"},
            "view": {"name": "Capsule fixture, top camera", "description": "Aligned capsule, light background"},
            "val_fraction": 0.2,
            "split_seed": 0,
            "approved_by": "Benchmark configuration (Foundry developers)",
            "regions": [
                {"name": "Capsule shell", "polygon": SHELL, "fmea_keys": ["CAP-01", "CAP-03", "CAP-04", "CAP-05"],
                 "restrict_to_foreground": True},
                {"name": "Body imprint zone", "polygon": IMPRINT, "fmea_keys": ["CAP-02"],
                 "restrict_to_foreground": True},
            ],
            "label_mapping": {"crack": "CAP-01", "faulty_imprint": "CAP-02", "poke": "CAP-03", "scratch": "CAP-04",
                              "squeeze": "CAP-05"},
        },
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Benchmark documents written to", OUT)


if __name__ == "__main__":
    main()
