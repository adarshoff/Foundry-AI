"""Run the evaluation suite from the command line and print a summary.

    python scripts/evaluate.py            # uses FOUNDRY_* settings (Gemini if configured)
    FOUNDRY_LLM_PROVIDER=local python scripts/evaluate.py

Results are written to data/evaluation/results/latest.json (same report as the UI).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.deps import llm_dep  # noqa: E402
from app.api.insights import run_evaluation  # noqa: E402


def pct(x):
    return "   -  " if x is None else f"{100 * x:5.1f}%"


def main() -> None:
    report = run_evaluation(llm_dep())
    print(f"LLM: {report['llm']['provider']} {report['llm'].get('model') or ''}")
    for s in report["sets"]:
        ex = s["extraction"]
        print(f"\n## {s['name']}  ({s['items']} labelled failure modes)")
        print(f"   extraction field accuracy: FMEA {pct(ex['fmea']['field_accuracy'])}  "
              f"control plan {pct(ex['control_plan']['field_accuracy'])}")
        print(f"   {'system':45s} {'P':>6} {'R':>6} {'F1':>6} {'Acc':>6}  TP FP FN TN  ms")
        for sysr in s["systems"]:
            if "error" in sysr:
                print(f"   {sysr['system']:45s} ERROR {sysr['error'][:60]}")
                continue
            g = sysr["gap_detection"]
            print(f"   {sysr['system']:45s} {pct(g['precision'])} {pct(g['recall'])} {pct(g['f1'])} "
                  f"{pct(sysr['classification_accuracy'])}  {g['tp']:2d} {g['fp']:2d} {g['fn']:2d} {g['tn']:2d}  "
                  f"{sysr['duration_ms']}")
    print("\nReference labels are synthetic demo data, not reviewed by a qualified specialist.")


if __name__ == "__main__":
    main()
