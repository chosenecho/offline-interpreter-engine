"""Recheck repeated Harmony matrix results for ONE decoder and backend."""
import argparse
import json
import math
from pathlib import Path
from harmony_replay import SINGLE, DIALOG
from score_replay import GATE_VERSION, SNAPSHOT_VERSION, add_score_flags, check_gates, gate_options, replay_id


def qualification_options(snapshot, defaults, require_speech):
    gate = snapshot.get("gate")
    if snapshot.get("schemaVersion") != SNAPSHOT_VERSION or not isinstance(gate, dict):
        raise ValueError("Missing or unsupported snapshot metadata; rerun the device replay")
    if gate.get("version") != GATE_VERSION or gate.get("enabled") is not True:
        raise ValueError("Unsupported or disabled gate")
    if gate.get("passed") is not True or gate.get("failures") != []:
        raise ValueError("Original gate failed or incomplete; see gate.log")
    options = gate.get("options")
    if not isinstance(options, dict) or options.keys() != defaults.keys():
        raise ValueError("Incomplete gate options")
    for key, default in defaults.items():
        value = options[key]
        if isinstance(default, bool):
            valid = type(value) is bool
        else:
            valid = (value is None and default is None) or (
                type(value) in (int, float) and math.isfinite(value) and value >= 0)
        if not valid:
            raise ValueError(f"Invalid gate option {key}")
    if not options["gate_require_ref_boundaries"] or (require_speech and not options["gate_require_speech"]):
        raise ValueError("Missing required reference or speech checks")
    return options


def qualify(runs, backend, require_speech=False):
    parser = argparse.ArgumentParser()
    add_score_flags(parser)
    args = parser.parse_args(["--gate", "--gate-require-ref-boundaries"])
    failures = []
    defaults = gate_options(args)
    expected = None
    seen = {}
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
        try:
            uid = replay_id(snapshot.get("runId"))
            if uid != replay_id(status.get("runId")):
                raise ValueError("Status and snapshot runId differ")
            if uid in seen:
                raise ValueError(f"Duplicate runId {uid}, already in {seen[uid]}")
            seen[uid] = run
            options = qualification_options(snapshot, defaults, require_speech)
            if expected is not None and options != expected:
                raise ValueError("Mixed gate options across runs")
            expected = options
        except ValueError as error:
            failures.append(f"{run}: {error}")
            continue
        original = argparse.Namespace(**options)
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
            # A custom scoring profile cannot relax the matrix's mandatory limits.
            errors = check_gates(row, original)
            if options != defaults:
                errors.extend(check_gates(row, args))
            failures.extend(f"{run}: {msg}" for msg in dict.fromkeys(errors))
    return failures


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--backend", choices=["cpu", "kleidiai"], required=True)
    cli.add_argument("--require-speech", action="store_true", help="Reject non-speech runs")
    cli.add_argument("runs", nargs="+", type=Path)
    opts = cli.parse_args()
    errors = qualify(opts.runs, opts.backend, opts.require_speech)
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Passed {len(opts.runs)} paired-fixture runs")
