"""Generate the synthetic sample projects and audit reference labels.

All content is SYNTHETIC SAMPLE DATA created for Foundry AI. Reference labels are
expert-style labels written by the developers and have NOT been reviewed by a
qualified FMEA / quality specialist.

The samples deliberately use different document schemas so that the generic
pipeline is exercised on more than one template family:

  brake_corner_module   AIAG-4 PFMEA (Excel, single header row, merged cells)
                        + control plan PDF with company-style single-row headers
  door_handle           AIAG-VDA 2019 PFMEA (Excel, grouped two-row header, FM/FC/FE/PC/DC
                        abbreviations) + AIAG control plan PDF (grouped "Characteristics"
                        and "Methods" headers, no component or responsible columns)
  coolant_pump          held-out audit reference set (FMEA as PDF, control plan as Excel)

Outputs
  data/samples/<id>/                 sample projects (manifest.json + files)
  data/evaluation/reference/<set>/   labelled reference sets used by the audit evaluation

Run:  python scripts/generate_sample_data.py   (then scripts/generate_sample_models.py for the GLB files)
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "data" / "samples"
DEMO = SAMPLES / "brake_corner_module"
DOOR = SAMPLES / "door_handle"
REF = ROOT / "data" / "evaluation" / "reference"
LABEL_STATUS = ("SAMPLE REFERENCE DATA - synthetic, labelled by the Foundry developers; "
                "not reviewed by a qualified FMEA/quality specialist")

FMEA_COLS = ["FMEA ID", "Process Step", "Component", "Potential Failure Mode", "Potential Effect(s) of Failure",
             "SEV", "Potential Cause(s)", "OCC", "Current Process Controls - Prevention",
             "Current Process Controls - Detection", "DET", "RPN", "Recommended Actions"]
FMEA_KEYS = ["record_id", "process_step", "component_id", "failure_mode", "failure_effect", "severity",
             "potential_cause", "occurrence", "prevention_controls", "detection_controls", "detection", None,
             "recommended_actions"]

CP_COLS = ["CP ID", "Process Step", "Part / Component", "Characteristic", "Evaluation / Control Method",
           "Specification / Tolerance", "Sample Size / Frequency", "Responsible", "Reaction Plan",
           "Machine / Device / Tool"]
CP_KEYS = ["record_id", "process_step", "component_id", "characteristic", "control_method", "acceptance_criteria",
           "frequency", "responsible_role", "reaction_plan", "linked_equipment"]

# ---------------------------------------------------------------------------
# Demo scenario: front brake corner module (hub, bearing, studs, disc, caliper bracket)
# ---------------------------------------------------------------------------

DEMO_FMEA = [
    ["FM-001", "OP10 Hub bearing press-in", "BRG-210", "Bearing not fully seated in knuckle bore",
     "Bearing noise, premature wear, wheel-end play", 8, "Press force / stroke variation", 4,
     "Press stroke end-stop verified at set-up", "Press force-displacement monitoring", 3, None, None],
    ["FM-007", "OP10 Hub bearing press-in", "BRG-210", "Insufficient bearing grease quantity",
     "Premature bearing wear", 6, "Grease dispenser nozzle blockage", 3, "Dispenser preventive maintenance",
     "Grease weight check", 5, None, None],
    ["FM-002", "OP20 Wheel stud press", "STD-220", "Wheel stud not fully seated in hub flange",
     "Stud loosening, wheel detachment risk", 9, "Debris in stud hole; press misalignment", 3,
     "Hole cleaning before pressing", "Stud head seating check", 4, None, None],
    ["FM-003", "OP30 Caliper bracket bolting", "BLT-410", "Incorrect caliper bracket bolt torque",
     "Bracket loosening, brake noise, loss of braking performance", 10,
     "Nutrunner calibration drift; wrong tightening program", 3, "Nutrunner preventive maintenance",
     "Torque monitoring", 4, None, "Review torque strategy"],
    ["FM-008", "OP30 Caliper bracket bolting", "CBR-400", "Caliper bracket mounting face damaged (burrs, dents)",
     "Uneven clamping, brake noise", 6, "Handling damage during transport", 2, "Dedicated handling trays",
     "Visual inspection", 6, None, None],
    ["FM-004", "OP40 Brake disc assembly", "DSC-300", "Excessive brake disc lateral runout",
     "Brake judder, pedal pulsation", 7, "Corrosion or debris between hub face and disc", 4,
     "Hub face cleaning before disc fitment", "Runout check", 5, None, None],
    ["FM-009", "OP45 Hub nut tightening", "HUB-200", "Insufficient tightening force on hub nut",
     "Bearing preload loss, wheel-end play", 8, "Nutrunner fault; operator interrupts cycle", 3,
     "Nutrunner preventive maintenance", "Audit check", 4, None, None],
    ["FM-005", "OP50 Dust shield installation", "DSH-500", "Dust shield retaining clip not engaged",
     "Shield rattle; contact with disc causing noise", 5, "Clip deformed; operator omission", 4,
     "Work instruction", None, 6, None, None],
    ["FM-006", "OP60 Wheel speed sensor installation", "WSS-600", "Sensor connector not fully latched",
     "ABS warning lamp; loss of wheel-speed signal", 8, "Operator does not push connector until click", 3,
     "Connector with secondary lock (CPA)", "Push-pull check", 5, None, None],
]

DEMO_CP_REV_A = [
    ["CP-010", "OP10 Hub bearing press-in", "BRG-210", "Bearing press-in force",
     "Force-displacement monitoring on servo press", "18-26 kN at end of stroke", "100%", "Operator",
     "Inform as required", "Servo press P-10"],
    ["CP-015", "OP10 Hub bearing press-in", "BRG-210", "Grease fill weight",
     "Weigh bearing before and after dispensing", "8-10 g", "1 per 2 hours", "Line operator", None,
     "Scale SC-11"],
    ["CP-020", "OP20 Wheel stud press", "STD-220", "Stud head seating",
     "Feeler gauge check under stud head", "No gap: 0.05 mm feeler must not enter", "5 pcs per shift",
     "Quality inspector", "Quarantine parts since last good check, re-press and 100% re-inspect",
     "Feeler gauge FG-02"],
    ["CP-030", "OP30 Caliper bracket bolting", "BLT-410", "Bolt torque", "Torque monitoring by DC nutrunner",
     None, "100%", "Operator", None, "Nutrunner NR-30"],
    ["CP-035", "OP30 Caliper bracket bolting", "CBR-400", "Mounting face condition", "Visual inspection", "OK",
     "Each part", "Operator", "Scrap damaged bracket and record on shift report", None],
    ["CP-040", "OP40 Brake disc assembly", None, "Rotor face wobble (TIR)",
     "Dial indicator sweep on mounted rotor", "TIR max. 0.05 mm", "1 per hour", "Line operator",
     "Stop line, clean hub face, re-check last 10 assemblies", "Dial indicator fixture F-40"],
    ["CP-045", "OP45 Hub nut tightening", "HUB-200", "Hub nut torque",
     "Assembly torque verification with audit wrench", "280-320 N·m", "5 pcs per shift", "Quality inspector",
     "Quarantine shift production, retighten and re-verify, notify quality engineer", "Audit wrench AW-45"],
    ["CP-060", "OP70 End-of-line test", "WSS-600", "Connector latch engagement",
     "Push-pull check by hand, CPA closed", "Connector does not release; CPA fully closed", "100%", "Operator",
     "Re-seat connector and repeat check; red-bin if CPA damaged", None],
]

# Revision B: engineer-approved documentation improvements for FM-003, FM-007 and FM-005.
DEMO_CP_REV_B = [list(r) for r in DEMO_CP_REV_A]
for row in DEMO_CP_REV_B:
    if row[0] == "CP-030":
        row[5] = "Final torque 110-130 N·m; angle window per drawing DWG-4410"
        row[8] = ("Stop station; quarantine parts since last good check; re-torque with new bolts; "
                  "notify quality engineer")
    if row[0] == "CP-015":
        row[8] = "Hold parts since last check; re-grease and re-weigh; quarantine if out of range"
DEMO_CP_REV_B.insert(7, ["CP-055", "OP50 Dust shield installation", "DSH-500", "Dust shield clip engagement",
                         "Visual and tactile check of all 3 clips", "All 3 clips fully engaged, no gap", "100%",
                         "Operator", "Re-seat clips; replace shield if a clip is deformed; red-bin deformed shields",
                         None])

DEMO_LABELS = [
    ("FM-001", "requires_review", ["CP-010"], "Related control with ambiguous reaction plan ('Inform as required')"),
    ("FM-007", "potentially_inadequate", ["CP-015"], "Related control missing a reaction plan"),
    ("FM-002", "documented_coverage", ["CP-020"], "Clearly documented coverage"),
    ("FM-003", "potentially_inadequate", ["CP-030"], "Torque monitoring exists but no limits and no reaction plan"),
    ("FM-008", "requires_review", ["CP-035"], "Related control with non-specific acceptance criterion ('OK')"),
    ("FM-004", "documented_coverage", ["CP-040"], "Valid control described with different terminology "
                                                  "(runout vs rotor wobble/TIR)"),
    ("FM-009", "documented_coverage", ["CP-045"], "Different terminology (tightening force vs torque verification)"),
    ("FM-005", "no_matching_control", [], "Failure mode without any matching control"),
    ("FM-006", "requires_review", ["CP-060"], "Control documented at a different process step (OP70 vs OP60)"),
]
DEMO_LABELS_REV_B = {"FM-007": ("documented_coverage", ["CP-015"]), "FM-003": ("documented_coverage", ["CP-030"]),
                     "FM-005": ("documented_coverage", ["CP-055"])}

# ---------------------------------------------------------------------------
# Held-out evaluation set: electric coolant pump (formats swapped: FMEA PDF, CP Excel)
# ---------------------------------------------------------------------------

EVAL_FMEA = [
    ["E-01", "OP10 Shaft and bearing press", "SHF-01", "Bearing press depth out of tolerance",
     "Shaft play, noise", 7, "Press stop wear", 3, "Press stop check at set-up", "Height gauge", 4, None, None],
    ["E-13", "OP10 Shaft and bearing press", "SHF-01", "Shaft surface scratched",
     "Seal leakage over life", 5, "Handling without protective sleeve", 3, "Protective sleeves", "Visual check", 6,
     None, None],
    ["E-02", "OP20 Impeller press-fit", "IMP-02", "Impeller loose on shaft (insufficient interference)",
     "Loss of coolant flow, engine overheating", 8, "Shaft undersize; bore oversize", 3, "Supplier dimensional PPAP",
     "Push-off test", 5, None, None],
    ["E-12", "OP20 Impeller press-fit", "IMP-02", "Impeller axial position incorrect, contacts cover",
     "Noise, impeller damage", 7, "Press stop set incorrectly", 3, "Set-up approval", "Clearance check", 5, None,
     None],
    ["E-03", "OP30 Seal installation", "SEAL-03", "Mechanical seal damaged during installation",
     "Coolant leak", 8, "No lubrication of lead-in chamfer", 4, "Work instruction", None, 6, None, None],
    ["E-04", "OP30 Seal installation", "SEAL-03", "Seal not fully seated", "Coolant leak", 7,
     "Press stroke too short", 3, "Stroke limit", "Depth check", 5, None, None],
    ["E-05", "OP40 Housing bolting", "HSG-04", "Housing bolts under-torqued", "Housing joint leak, vibration", 8,
     "EC tool not calibrated", 3, "Tool calibration plan", "Tool OK/NOK signal", 4, None, None],
    ["E-06", "OP40 Housing bolting", "HSG-04", "Gasket missing between housing halves", "External coolant leak",
     9, "Operator omission", 2, "Kitting of gaskets", "Camera presence check", 6, None, None],
    ["E-07", "OP50 Motor connector soldering", "CON-05", "Cold or insufficient solder joint on motor connector",
     "Intermittent pump operation", 7, "Soldering iron temperature too low", 3, "Iron temperature check",
     "Visual inspection", 6, None, None],
    ["E-14", "OP50 Motor connector soldering", "CON-05", "Connector pin bent", "No electrical contact", 6,
     "Misalignment when mating", 3, "Guided fixture", None, 5, None, None],
    ["E-08", "OP60 Leak test", "PMP-00", "External leak at housing joint", "Coolant loss, engine damage", 8,
     "Gasket or seal defect", 3, "Upstream controls", "Air leak test", 3, None, None],
    ["E-09", "OP70 Labelling", "PMP-00", "Traceability label illegible or wrong",
     "Loss of traceability", 4, "Printer ribbon worn", 4, "Printer maintenance", "Barcode scan", 5, None, None],
    ["E-10", "OP80 End-of-line test", "MOT-06", "Pump speed below specification", "Insufficient coolant flow",
     7, "Motor winding defect", 2, "Supplier motor test", "EOL speed test", 3, None, None],
    ["E-11", "OP80 End-of-line test", "MOT-06", "Excessive operating noise", "Customer complaint", 5,
     "Bearing damage", 3, "Bearing handling", "NVH test", 6, None, None],
]

EVAL_CP = [
    ["CPE-10", "OP10 Shaft and bearing press", "SHF-01", "Bearing axial position", "Height gauge measurement",
     "12.00 +/- 0.05 mm from flange", "1 per hour", "Operator", "Stop, segregate parts since last check, adjust press stop",
     "Height gauge HG-1"],
    ["CPE-11", "OP10 Shaft and bearing press", "SHF-01", "Shaft surface finish", "Visual check under inspection light",
     "No visible scratches", "Per batch", "Operator", "Segregate and scrap scratched shafts", None],
    ["CPE-20", "OP20 Impeller press-fit", "IMP-02", "Impeller push-off force", "Destructive push-off test",
     "min. 1.2 kN", "1 per shift", "Lab technician", None, "Push-off rig PR-2"],
    ["CPE-21", "OP80 End-of-line test", "IMP-02", "Impeller-to-cover clearance", "Feeler gauge",
     "0.3-0.6 mm", "1 per shift", "Quality inspector", "Stop, adjust press stop, check last 50 parts", None],
    ["CPE-30", "OP30 Seal installation", "SEAL-03", "Seal installation depth", "Depth gauge", "Per drawing",
     "100%", "Operator", "Re-press seal; scrap if damaged", "Depth gauge DG-3"],
    ["CPE-40", "OP40 Housing bolting", "HSG-04", "Bolt tightening torque", "Torque-controlled EC tool with OK/NOK",
     "9.0 +/- 0.5 N·m", "100%", "Operator", "Tool locks out; re-torque under supervision; quarantine NOK parts",
     "EC tool T-40"],
    ["CPE-41", "OP40 Housing bolting", "HSG-04", "Gasket presence", "Vision camera presence check",
     "Gasket detected in groove", "100%", "Operator", "Notify supervisor", "Camera C-41"],
    ["CPE-50", "OP50 Motor connector soldering", "CON-05", "Solder joint quality",
     "Visual inspection per IPC-A-610", "IPC-A-610 Class 2", None, "Operator", "Rework joint and re-inspect", None],
    ["CPE-60", "OP60 Leak test", "PMP-00", "Leak rate", "Pressure decay air leak test",
     "max. 2 cc/min at 1.5 bar", "100%", "Automatic", "Auto-reject to red bin; analyse every leak failure",
     "Leak tester LT-60"],
    ["CPE-70", "OP70 Labelling", "PMP-00", "Label barcode readability", "Barcode scanner verification",
     "Grade C or better", "100%", "Automatic", "Reprint label; scrap misprinted labels", "Scanner S-70"],
    ["CPE-80", "OP80 End-of-line test", "MOT-06", "Rotational speed at 13.5 V", "EOL functional test bench",
     "4200-4800 rpm", "100%", "Automatic", "Reject unit; send to failure analysis", "EOL bench B-80"],
    ["CPE-81", "OP80 End-of-line test", "MOT-06", "Acoustic signature", "EOL NVH test", None, "100%", "Automatic",
     "Reject", "EOL bench B-80"],
]

EVAL_LABELS = [
    ("E-01", "documented_coverage", ["CPE-10"], "Clearly documented coverage"),
    ("E-13", "documented_coverage", ["CPE-11"], "Clearly documented coverage (attribute criterion)"),
    ("E-02", "potentially_inadequate", ["CPE-20"], "Different terminology; reaction plan missing"),
    ("E-12", "requires_review", ["CPE-21"], "Control at a different process step"),
    ("E-03", "no_matching_control", [], "No matching control"),
    ("E-04", "requires_review", ["CPE-30"], "Non-specific acceptance criterion ('Per drawing')"),
    ("E-05", "documented_coverage", ["CPE-40"], "Clearly documented coverage"),
    ("E-06", "requires_review", ["CPE-41"], "Ambiguous reaction plan ('Notify supervisor')"),
    ("E-07", "potentially_inadequate", ["CPE-50"], "Frequency missing"),
    ("E-14", "no_matching_control", [], "No matching control at the same step"),
    ("E-08", "documented_coverage", ["CPE-60"], "Clearly documented coverage"),
    ("E-09", "documented_coverage", ["CPE-70"], "Different terminology (illegible label vs barcode readability)"),
    ("E-10", "documented_coverage", ["CPE-80"], "Clearly documented coverage"),
    ("E-11", "potentially_inadequate", ["CPE-81"], "Acceptance criteria missing"),
]


# ---------------------------------------------------------------------------
# Sample 2: injection-moulded exterior door handle (AIAG-VDA PFMEA + AIAG control plan)
# ---------------------------------------------------------------------------

VDA_GROUPS = [  # (group label, number of columns); None = column header spans both header rows
    (None, 1), ("Structure Analysis (Step 2)", 4), ("Failure Analysis (Step 4)", 4),
    ("Risk Analysis (Step 5)", 5), ("Optimization (Step 6)", 2),
]
VDA_COLS = ["No.", "Process Item", "Process Step", "Process Work Element", "Component",
            "Failure Effect (FE)", "Severity (S)", "Failure Mode (FM)", "Failure Cause (FC)",
            "Current Prevention Controls (PC)", "Occurrence (O)", "Current Detection Controls (DC)", "Detection (D)",
            "AP", "Prevention Action", "Detection Action"]
VDA_KEYS = ["record_id", "product_id", "process_step", None, "component_id", "failure_effect", "severity",
            "failure_mode", "potential_cause", "prevention_controls", "occurrence", "detection_controls",
            "detection", None, "recommended_actions", "recommended_actions"]
ITEM = "Door handle DH-2210 (PA6-GF30)"

DOOR_FMEA = [
    ["DH-01", ITEM, "OP20 Injection moulding", "Injection moulding machine IMM-4", "MJ-110",
     "Handle breaks off under load; door cannot be opened", 9,
     "Crack at the thin mounting joint near the handle base",
     "Residual stress from excessive packing pressure; sharp internal corner at the joint",
     "Mould-flow simulation; packing pressure window in setup sheet", 4, "Visual inspection by operator", 6, "H",
     None, "Evaluate a dedicated crack inspection of the mounting joint"],
    ["DH-02", ITEM, "OP20 Injection moulding", "Injection moulding machine IMM-4", "HB-100",
     "Visible cosmetic defect; customer complaint", 5, "Burn marks near the injection gate",
     "Trapped air due to blocked venting; injection speed too high",
     "Vent cleaning every shift; injection speed set-point", 3, "Visual inspection against boundary sample", 5, "L",
     None, None],
    ["DH-03", ITEM, "OP30 Cooling and ejection", "Mould cooling circuit", "GR-120",
     "Gap and flush deviation to door panel; poor appearance", 6,
     "Surface deformation (warpage) of the grip after cooling",
     "Insufficient cooling time; mould temperature too high",
     "Cooling time fixed in process sheet; mould temperature control unit", 4, "Flatness check on fixture", 5, "M",
     None, None],
    ["DH-04", ITEM, "OP60 Packing and handling", "Operator", "GR-120", "Visible scratches; customer complaint", 4,
     "Surface scratches on the visible grip surface from handling", "Parts contacting each other in bulk bins",
     "Separating dunnage trays", 5, "Visual inspection at packing", 6, "L", None, None],
    ["DH-05", ITEM, "OP20 Injection moulding", "Injection moulding machine IMM-4", "EC-130",
     "End cap not retained; rattle noise", 7, "Short shot (incomplete fill) at the end cap clip",
     "Insufficient shot volume; partially blocked runner", "Shot-size monitoring on machine", 3,
     "Part weight check", 4, "M", None, None],
    ["DH-06", ITEM, "OP10 Material drying", "Dryer D-2", "HB-100", "Splay marks and reduced impact strength", 7,
     "Resin moisture content above limit before moulding", "Dryer temperature or dwell time too low",
     "Dryer temperature alarm", 3, "Moisture analyser check per lot", 4, "M", None, None],
    ["DH-07", ITEM, "OP50 Spring assembly", "Assembly fixture F-50", "RS-140",
     "Handle does not return to rest position", 8, "Return spring not engaged in pivot boss",
     "Spring not fully pushed onto the boss by the operator", "Assembly fixture with spring guide", 3,
     "Function test of handle return", 3, "M", None, None],
    ["DH-08", ITEM, "OP40 Degating", "Degating station", "HB-100", "Sharp edge; cosmetic defect", 3,
     "Gate vestige too high at the injection gate", "Worn degating blade",
     "Blade replacement every 50,000 cycles", 4, "Visual check", 5, "L", None, None],
]

AIAG_CP_GROUPS = [(None, 3), ("Characteristics", 3), (None, 1), ("Methods", 5), (None, 1)]
AIAG_CP_COLS = ["Part / Process Number", "Process Name / Operation Description",
                "Machine, Device, Jig, Tools for Mfg.", "No.", "Product", "Process", "Special Char. Class",
                "Product / Process Specification / Tolerance", "Evaluation / Measurement Technique", "Sample Size",
                "Sample Freq.", "Control Method", "Reaction Plan"]
# Extraction reference: fields as the pipeline should produce them (joinable columns combined with "; ").
AIAG_CP_KEYS = ["process_step", "process_step", "linked_equipment", "record_id", "characteristic", "characteristic",
                None, "acceptance_criteria", "inspection_type", "frequency", "frequency", "control_method",
                "reaction_plan"]

DOOR_CP_REV_A = [
    ["10", "Material drying", "Dryer D-2", "C-01", None, "Resin moisture content", None, "max. 0.02 %",
     "Moisture analyser", "1 sample", "per lot", "Lot release check sheet",
     "Hold lot; re-dry and re-test; quarantine if still above limit"],
    ["20", "Injection moulding", "IMM-4", "C-02", "Part weight", "Shot size", None, "38.0 - 39.5 g",
     "Electronic scale", "1 part", "every hour", "SPC chart",
     "Stop machine, segregate parts since last check, adjust shot size"],
    ["20", "Injection moulding", "IMM-4", "C-03", "Burn marks / discoloration at gate area", None, None,
     "No burn marks or discoloration visible at 50 cm under D65 light", "Visual comparison with boundary sample BS-02",
     "5 parts", "every hour", "Check sheet",
     "Quarantine parts since last good check; clean vents; re-inspect 100 %"],
    ["20", "Injection moulding", "IMM-4", "C-04", "General appearance of moulded part", None, None,
     "No visible defects per boundary sample BS-01", "Visual inspection", "100 %", "continuous",
     "Operator self-inspection", "Segregate suspect parts to red bin; inform shift leader"],
    ["30", "Cooling and ejection", "Check fixture CF-30", "C-05", "Grip surface flatness", None, None,
     "Max. gap 0.3 mm to check fixture", "Feeler gauge on check fixture", None, None, "SPC chart",
     "Stop, segregate parts, adjust cooling time"],
    ["60", "Packing", "Packing station", "C-07", "Appearance at packing", None, None, "OK", "Visual", "100 %",
     "each part", "Operator self-inspection", "Remove scratched parts and replace"],
    ["70", "End-of-line test", "Function tester FT-70", "C-06", "Handle return to rest position", None, None,
     "Returns fully within 1 s", "Function tester", "100 %", "each part", "Automatic tester interlock",
     "Reject part to red bin; re-check spring assembly"],
]
DOOR_CP_REV_B = [list(r) for r in DOOR_CP_REV_A]
for row in DOOR_CP_REV_B:
    if row[3] == "C-05":
        row[9], row[10] = "3 parts", "every 2 hours"
DOOR_CP_REV_B.insert(4, ["20", "Injection moulding", "IMM-4", "C-08",
                         "Cracks at the mounting joint near the handle base", None, "SC",
                         "No crack indication in mounting joint zone Z1 per boundary sample BS-07",
                         "Camera inspection and visual check under 3x magnifier", "100 %", "each part",
                         "Automated vision check with reject gate",
                         "Quarantine; 100 % re-inspection since last good part; notify quality engineer"])
DOOR_CP_REV_B.insert(6, ["40", "Degating", "Degating station", "C-09", "Gate vestige height", None, None,
                         "max. 0.5 mm", "Depth gauge", "5 parts", "per shift", "Check sheet",
                         "Replace blade; re-inspect parts since last check"])

DOOR_LABELS = [
    ("DH-01", "requires_review", ["C-04"], "Only a general visual inspection exists; the high-risk crack location at "
                                           "the mounting joint is not specifically covered"),
    ("DH-02", "documented_coverage", ["C-03"], "Clearly documented coverage"),
    ("DH-03", "potentially_inadequate", ["C-05"], "Related control without sample size / frequency"),
    ("DH-04", "requires_review", ["C-07"], "Related control with non-specific acceptance criterion ('OK')"),
    ("DH-05", "documented_coverage", ["C-02"], "Different terminology (short shot vs part weight / shot size)"),
    ("DH-06", "documented_coverage", ["C-01"], "Clearly documented coverage"),
    ("DH-07", "requires_review", ["C-06"], "Related control documented at a different process step (OP70 vs OP50)"),
    ("DH-08", "no_matching_control", [], "No control at the degating step"),
]
DOOR_LABELS_REV_B = {"DH-01": ("documented_coverage", ["C-08"]), "DH-03": ("documented_coverage", ["C-05"]),
                     "DH-08": ("documented_coverage", ["C-09"])}


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


def write_fmea_xlsx(path: Path, rows: list[list], title: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "PFMEA"
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = "SYNTHETIC SAMPLE DATA - Foundry AI sample document. Not a real production FMEA."
    ws["A3"] = "Team: Quality Engineering (sample) | Revision A"
    header_row = 5
    for c, h in enumerate(FMEA_COLS, start=1):
        cell = ws.cell(header_row, c, h)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="334155")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    r = header_row + 1
    start_of_step: dict[str, int] = {}
    for row in rows:
        values = list(row)
        s, o, d = values[5], values[7], values[10]
        values[11] = s * o * d if all(isinstance(x, int) for x in (s, o, d)) else None
        for c, v in enumerate(values, start=1):
            ws.cell(r, c, v).alignment = Alignment(wrap_text=True, vertical="top")
        start_of_step.setdefault(values[1], r)
        r += 1
    # Merge vertically repeated process-step cells, as is common in real PFMEA spreadsheets.
    steps = [row[1] for row in rows]
    i = 0
    while i < len(steps):
        j = i
        while j + 1 < len(steps) and steps[j + 1] == steps[i]:
            j += 1
        if j > i:
            ws.merge_cells(start_row=header_row + 1 + i, start_column=2, end_row=header_row + 1 + j, end_column=2)
        i = j + 1
    for col, width in zip("ABCDEFGHIJKLM", [9, 22, 11, 32, 30, 6, 30, 6, 28, 28, 6, 6, 22]):
        ws.column_dimensions[col].width = width
    wb.save(path)


def write_cp_xlsx(path: Path, rows: list[list], title: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Control Plan"
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = "SYNTHETIC DEMO DATA - Foundry AI sample document."
    for c, h in enumerate(CP_COLS, start=1):
        ws.cell(4, c, h).font = Font(bold=True)
    for r, row in enumerate(rows, start=5):
        for c, v in enumerate(row, start=1):
            ws.cell(r, c, v)
    wb.save(path)


def _pdf_table(path: Path, title: str, subtitle: str, cols: list[str], rows: list[list], widths: list[float]) -> None:
    style = ParagraphStyle("cell", fontName="Helvetica", fontSize=7, leading=8.5)
    head = ParagraphStyle("head", parent=style, fontName="Helvetica-Bold", textColor=colors.white)
    data = [[Paragraph(h, head) for h in cols]]
    for row in rows:
        data.append([Paragraph("" if v is None else str(v), style) for v in row])
    table = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#475569")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=title)
    t = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=13, leading=16)
    s = ParagraphStyle("s", fontName="Helvetica", fontSize=8, leading=10, textColor=colors.HexColor("#64748b"))
    doc.build([Paragraph(title, t), Paragraph(subtitle, s), Spacer(1, 4 * mm), table])


def write_cp_pdf(path: Path, rows: list[list], title: str, revision: str) -> None:
    _pdf_table(path, title, f"Revision {revision} | SYNTHETIC DEMO DATA - Foundry AI sample control plan", CP_COLS,
               rows, [16, 30, 20, 30, 38, 34, 22, 20, 46, 21])


def write_fmea_pdf(path: Path, rows: list[list], title: str) -> None:
    out = []
    for row in rows:
        r = list(row)
        r[11] = r[5] * r[7] * r[10]
        out.append(r)
    _pdf_table(path, title, "SYNTHETIC EVALUATION DATA - Foundry AI sample PFMEA", FMEA_COLS, out,
               [13, 26, 15, 32, 30, 9, 30, 9, 28, 26, 9, 9, 21])


def write_vda_fmea_xlsx(path: Path, rows: list[list], title: str) -> None:
    """AIAG-VDA style worksheet: group header row with merged cells above a sub-header row."""
    wb = Workbook()
    ws = wb.active
    ws.title = "PFMEA (AIAG-VDA)"
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = "SYNTHETIC SAMPLE DATA - Foundry AI sample document. Not a real production FMEA."
    group_row, sub_row = 4, 5
    col = 1
    fill = PatternFill("solid", fgColor="1F3A5F")
    for label, span in VDA_GROUPS:
        if label is None:
            for c in range(col, col + span):
                ws.cell(group_row, c, VDA_COLS[c - 1])
                ws.merge_cells(start_row=group_row, start_column=c, end_row=sub_row, end_column=c)
        else:
            ws.cell(group_row, col, label)
            ws.merge_cells(start_row=group_row, start_column=col, end_row=group_row, end_column=col + span - 1)
            for c in range(col, col + span):
                ws.cell(sub_row, c, VDA_COLS[c - 1])
        col += span
    for r in (group_row, sub_row):
        for c in range(1, len(VDA_COLS) + 1):
            cell = ws.cell(r, c)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = fill
            cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    for i, row in enumerate(rows):
        for c, v in enumerate(row, start=1):
            ws.cell(sub_row + 1 + i, c, v).alignment = Alignment(wrap_text=True, vertical="top")
    for i, width in enumerate([7, 18, 18, 18, 10, 26, 7, 30, 30, 28, 7, 26, 7, 5, 18, 24]):
        ws.column_dimensions[chr(ord("A") + i)].width = width
    wb.save(path)


def write_aiag_cp_pdf(path: Path, rows: list[list], title: str, revision: str) -> None:
    """AIAG control plan layout: grouped 'Characteristics' and 'Methods' header cells (row and column spans)."""
    style = ParagraphStyle("cell", fontName="Helvetica", fontSize=6.5, leading=8)
    head = ParagraphStyle("head", parent=style, fontName="Helvetica-Bold", textColor=colors.white)
    group_cells: list = []
    sub_cells: list = []
    spans = []
    col = 0
    for label, span in AIAG_CP_GROUPS:
        if label is None:
            for c in range(col, col + span):
                group_cells.append(Paragraph(AIAG_CP_COLS[c], head))
                sub_cells.append("")
                spans.append(("SPAN", (c, 0), (c, 1)))
        else:
            group_cells.append(Paragraph(label, head))
            group_cells.extend([""] * (span - 1))
            spans.append(("SPAN", (col, 0), (col + span - 1, 0)))
            sub_cells.extend(Paragraph(AIAG_CP_COLS[c], head) for c in range(col, col + span))
        col += span
    data = [group_cells, sub_cells] + [[Paragraph("" if v is None else str(v), style) for v in r] for r in rows]
    widths = [14, 24, 22, 11, 30, 22, 12, 36, 30, 14, 19, 24, 39]
    table = Table(data, colWidths=[w * mm for w in widths], repeatRows=2)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#475569")),
        ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#1F3A5F")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ] + spans))
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=title)
    t = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=13, leading=16)
    s = ParagraphStyle("s", fontName="Helvetica", fontSize=8, leading=10, textColor=colors.HexColor("#64748b"))
    doc.build([Paragraph(title, t),
               Paragraph(f"Part number DH-2210 | Production control plan | Revision {revision} | "
                         "SYNTHETIC SAMPLE DATA - Foundry AI", s), Spacer(1, 4 * mm), table])


def vda_reference(rows: list[list]) -> list[dict]:
    refs = []
    for row in rows:
        ref: dict = {}
        for key, value in zip(VDA_KEYS, row):
            if key is None:
                continue
            if key == "recommended_actions":
                parts = [p for p in (ref.get(key), value) if p]
                ref[key] = "; ".join(parts) if parts else None
            else:
                ref[key] = value
        refs.append(ref)
    return refs


def aiag_cp_reference(rows: list[list]) -> list[dict]:
    refs = []
    for row in rows:
        ref: dict = {}
        for key, value in zip(AIAG_CP_KEYS, row):
            if key is None:
                continue
            if key in ref:
                parts = [p for p in (ref[key], value) if p]
                ref[key] = "; ".join(str(p) for p in parts) if parts else None
            else:
                ref[key] = value
        refs.append(ref)
    return refs


def fmea_reference(rows: list[list]) -> list[dict]:
    refs = []
    for row in rows:
        ref = {k: v for k, v in zip(FMEA_KEYS, row) if k}
        refs.append(ref)
    return refs


def cp_reference(rows: list[list]) -> list[dict]:
    return [dict(zip(CP_KEYS, row)) for row in rows]


def write_reference(folder: Path, name: str, fmea_file: str, cp_file: str, labels, fmea_rows, cp_rows,
                    fmea_ref=None, cp_ref=None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "name": name,
        "label_status": LABEL_STATUS,
        "fmea_file": fmea_file,
        "control_plan_file": cp_file,
        "labels": [{"fmea_key": k, "expected_class": c, "expected_controls": ctl, "scenario": s}
                   for k, c, ctl, s in labels],
        "extraction_reference": {"fmea": fmea_ref or fmea_reference(fmea_rows),
                                 "control_plan": cp_ref or cp_reference(cp_rows)},
    }
    (folder / "reference.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def write_manifest(folder: Path, manifest: dict) -> None:
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    DEMO.mkdir(parents=True, exist_ok=True)
    DOOR.mkdir(parents=True, exist_ok=True)

    # --- Sample 1: brake corner module (AIAG-4) -------------------------------------------------------
    fmea_name = "PFMEA_BrakeCornerModule_RevA.xlsx"
    cp_a, cp_b = "ControlPlan_BrakeCornerModule_RevA.pdf", "ControlPlan_BrakeCornerModule_RevB.pdf"
    write_fmea_xlsx(DEMO / fmea_name, DEMO_FMEA, "Process FMEA - Front Brake Corner Module (sample)")
    write_cp_pdf(DEMO / cp_a, DEMO_CP_REV_A, "Control Plan - Front Brake Corner Module (sample)", "A")
    write_cp_pdf(DEMO / cp_b, DEMO_CP_REV_B, "Control Plan - Front Brake Corner Module (sample)", "B")
    write_manifest(DEMO, {
        "id": "brake_corner_module",
        "name": "Brake Corner Module - Line 3 (Sample)",
        "product": "Front brake corner module assembly",
        "description": "Synthetic sample: brake corner module assembly line (hub bearing, wheel studs, caliper "
                       "bracket, brake disc, dust shield, wheel speed sensor). AIAG-4 PFMEA and company control "
                       "plan. All documents are sample data.",
        "data_status": LABEL_STATUS,
        "documents": [{"file": fmea_name, "kind": "fmea"}, {"file": cp_a, "kind": "control_plan"},
                      {"file": cp_b, "kind": "control_plan", "revision": True}],
        "model": {"file": "brake_corner_module.glb", "component_mapping": "component_mapping.json"},
        "auto_audit": True,
    })
    demo_ref = REF / "brake_corner_demo"
    write_reference(demo_ref, "Brake corner module (sample, rev A)", fmea_name, cp_a, DEMO_LABELS, DEMO_FMEA,
                    DEMO_CP_REV_A)
    shutil.copy(DEMO / fmea_name, demo_ref / fmea_name)
    shutil.copy(DEMO / cp_a, demo_ref / cp_a)
    rev_b_labels = [(k, *DEMO_LABELS_REV_B[k], s + " -> addressed in rev B") if k in DEMO_LABELS_REV_B else (k, c, ctl, s)
                    for k, c, ctl, s in DEMO_LABELS]
    demo_ref_b = REF / "brake_corner_demo_revB"
    write_reference(demo_ref_b, "Brake corner module (sample, rev B)", fmea_name, cp_b, rev_b_labels,
                    DEMO_FMEA, DEMO_CP_REV_B)
    shutil.copy(DEMO / fmea_name, demo_ref_b / fmea_name)
    shutil.copy(DEMO / cp_b, demo_ref_b / cp_b)

    # --- Sample 2: door handle (AIAG-VDA PFMEA + AIAG control plan) --------------------------------------
    dfmea = "PFMEA_DoorHandle_DH2210_AIAG-VDA.xlsx"
    dcp_a, dcp_b = "ControlPlan_DoorHandle_DH2210_RevA.pdf", "ControlPlan_DoorHandle_DH2210_RevB.pdf"
    write_vda_fmea_xlsx(DOOR / dfmea, DOOR_FMEA, "Process FMEA (AIAG-VDA) - Exterior Door Handle DH-2210 (sample)")
    write_aiag_cp_pdf(DOOR / dcp_a, DOOR_CP_REV_A, "Control Plan - Exterior Door Handle DH-2210 (sample)", "A")
    write_aiag_cp_pdf(DOOR / dcp_b, DOOR_CP_REV_B, "Control Plan - Exterior Door Handle DH-2210 (sample)", "B")
    write_manifest(DOOR, {
        "id": "door_handle",
        "name": "Exterior Door Handle DH-2210 (Sample)",
        "product": "Injection-moulded automotive exterior door handle",
        "description": "Synthetic sample: injection-moulded PA6-GF30 door handle. AIAG-VDA PFMEA with grouped "
                       "headers and an AIAG-format control plan. All documents are sample data; no real "
                       "door-handle defect images exist for this sample, so real-defect validation is not available.",
        "data_status": LABEL_STATUS,
        "documents": [{"file": dfmea, "kind": "fmea"}, {"file": dcp_a, "kind": "control_plan"},
                      {"file": dcp_b, "kind": "control_plan", "revision": True}],
        "model": {"file": "door_handle_dh2210.glb", "component_mapping": "component_mapping.json"},
        "auto_audit": True,
    })
    fref, cref = vda_reference(DOOR_FMEA), aiag_cp_reference(DOOR_CP_REV_A)
    door_ref = REF / "door_handle_sample"
    write_reference(door_ref, "Door handle (sample, rev A, AIAG-VDA / AIAG schemas)", dfmea, dcp_a, DOOR_LABELS,
                    DOOR_FMEA, DOOR_CP_REV_A, fref, cref)
    shutil.copy(DOOR / dfmea, door_ref / dfmea)
    shutil.copy(DOOR / dcp_a, door_ref / dcp_a)
    door_b_labels = [(k, *DOOR_LABELS_REV_B[k], s + " -> addressed in rev B") if k in DOOR_LABELS_REV_B
                     else (k, c, ctl, s) for k, c, ctl, s in DOOR_LABELS]
    door_ref_b = REF / "door_handle_sample_revB"
    write_reference(door_ref_b, "Door handle (sample, rev B)", dfmea, dcp_b, door_b_labels, DOOR_FMEA,
                    DOOR_CP_REV_B, fref, aiag_cp_reference(DOOR_CP_REV_B))
    shutil.copy(DOOR / dfmea, door_ref_b / dfmea)
    shutil.copy(DOOR / dcp_b, door_ref_b / dcp_b)

    # --- Held-out audit reference set -------------------------------------------------------------------
    eval_dir = REF / "coolant_pump_heldout"
    eval_dir.mkdir(parents=True, exist_ok=True)
    write_fmea_pdf(eval_dir / "PFMEA_CoolantPump.pdf", EVAL_FMEA, "Process FMEA - Electric Coolant Pump (sample)")
    write_cp_xlsx(eval_dir / "ControlPlan_CoolantPump.xlsx", EVAL_CP, "Control Plan - Electric Coolant Pump (sample)")
    write_reference(eval_dir, "Electric coolant pump (held-out set)", "PFMEA_CoolantPump.pdf",
                    "ControlPlan_CoolantPump.xlsx", EVAL_LABELS, EVAL_FMEA, EVAL_CP)
    print("Sample and reference data written to", SAMPLES, "and", REF)


if __name__ == "__main__":
    main()
