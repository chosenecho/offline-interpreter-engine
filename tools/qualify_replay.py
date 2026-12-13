"""Recheck repeated Harmony matrix results for ONE decoder and backend."""
import argparse
import json
import math
from pathlib import Path
from harmony_replay import SINGLE, DIALOG
from score_replay import add_score_flags, check_gates


def qualify(runs, backend):
    parser = argparse.ArgumentParser()
    add_score_flags(parser)
    args = parser.parse_args(["--gate", "--gate-require-ref-boundaries"])
    failures = []
    seen = set()
    variants = {v for v in ("q4_k_m", "q8_0") if all(
        run.name == v or run.name.endswith("-" + v) for run in runs)}
    if len(variants) != 1:
        failures.append("Use one decoder per comparison, preserving the q4_k_m or q8_0 directory suffix")
    if len(runs) < 3:
        failures.append("Need at least three runs")
    for run in runs:
        status = json.loads((run / "status.json").read_text(encoding="utf-8"))
        for key in ("asrBackend", "translatorBackend"):
            if not status[key].endswith("-" + backend + ")"):
                failures.append(f"{run}: unexpected {key}")
        snapshot = json.loads((run / "result.json").read_text(encoding="utf-8"))
        if snapshot["savedAtMs"] in seen:
            failures.append(f"{run}: duplicate snapshot")
        seen.add(snapshot["savedAtMs"])
        rows = snapshot["results"]
        if sorted(r["fileName"] for r in rows) != sorted([SINGLE, DIALOG]):
            failures.append(f"{run}: incomplete fixture pair")
            continue
        for row in rows:
            if row["targetLang"] != "zh" or not all(
                isinstance(row[k], (int, float)) and math.isfinite(row[k]) and row[k] >= 0
                for k in ("wer", "der", "refSentenceP90LatencyMs", "maxE2eLatencyMs")
            ):
                failures.append(f"{run}: missing reference metrics or unexpected target")
                continue
            failures.extend(f"{run}: {msg}" for msg in check_gates(row, args))
    return failures


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--backend", choices=["cpu", "kleidiai"], required=True)
    cli.add_argument("runs", nargs="+", type=Path)
    opts = cli.parse_args()
    errors = qualify(opts.runs, opts.backend)
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Passed {len(opts.runs)} paired-fixture runs")
